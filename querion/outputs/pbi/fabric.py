"""Publish a project through the Fabric REST API, signed in as a service principal.

Reference (read December 2026): learn.microsoft.com/rest/api/fabric, the pages on semantic models,
reports and long-running operations, and learn.microsoft.com/rest/api/power-bi/datasets for the
refresh. The secret goes to Microsoft's sign-in address only and the tokens to the two API
addresses only. A redirect is refused, and no message ever holds a secret or a token.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx

LOGIN, FABRIC, POWER_BI = "https://login.microsoftonline.com", "https://api.fabric.microsoft.com", "https://api.powerbi.com"
SCOPES = {FABRIC: "https://api.fabric.microsoft.com/.default", POWER_BI: "https://analysis.windows.net/powerbi/api/.default"}
MARK = "Made by Querion."
RIGHTS = """Let service principals use the Fabric and Power BI APIs in the admin portal, and give this one the role \
Contributor in the workspace."""
MOST = 128 * 1024 * 1024  # what Fabric takes in one request
_ID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


class FabricError(RuntimeError):
    """Something a person can act on. The message never holds a credential."""


@dataclass
class Published:
    model: str
    report: str
    url: str
    created: bool  # False: a report from before was replaced
    refreshed: bool  # the data is loaded
    note: str = ""


class Workspace:
    def __init__(
        self,
        tenant: str,
        client_id: str,
        client_secret: str,
        workspace: str,
        *,
        wait: float = 600.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,252}", tenant):
            raise FabricError("The tenant should be its id or its domain, for example contoso.onmicrosoft.com.")
        if not _ID.fullmatch(client_id):
            raise FabricError("The client id should be the id of an app registration in Microsoft Entra.")
        if not _ID.fullmatch(workspace):
            raise FabricError("The workspace should be its id: the part after /groups/ in the address of the workspace.")
        if not client_secret:
            raise FabricError("Publishing to Power BI needs the secret of the app registration.")
        self.tenant, self.client_id, self._secret, self.workspace, self.wait = tenant, client_id, client_secret, workspace, wait
        self._tokens: dict[str, tuple[str, float]] = {}
        self._http = client or httpx.AsyncClient(timeout=60, follow_redirects=False)
        self.pause = asyncio.sleep

    async def __aenter__(self) -> Workspace:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self._http.aclose()

    def __repr__(self) -> str:
        return f"Workspace({self.workspace!r})"

    async def publish(self, files: Mapping[str, bytes], *, name: str = "", refresh: bool = True, replace: bool = False) -> Published:
        """The model first, then the report on it, then the data."""
        model, report = _parts(files, ".SemanticModel/"), _parts(files, ".Report/")
        if not model or not report:
            raise FabricError("This is not a project that Querion made: it has no model or no report.")
        name = name or json.loads(report[".platform"])["metadata"]["displayName"]
        old_model, old_report = await self._find("semanticModels", name), await self._find("reports", name)
        for kind, old in (("model", old_model), ("report", old_report)):
            if old and MARK not in (old.get("description") or "") and not replace:
                raise FabricError(
                    f"The workspace has a {kind} called '{name}' that Querion did not make, so it was left alone. Choose another name."
                )
        model_id = await self._put("semanticModels", name, model, old_model, purge=refresh)
        report["definition.pbir"] = _on_model(report["definition.pbir"], model_id)
        report_id = await self._put("reports", name, report, old_report)
        done, note = await self._refresh(model_id) if refresh else (False, "The data is not loaded yet. Refresh the model in Power BI.")
        url = f"https://app.powerbi.com/groups/{self.workspace}/reports/{report_id}"
        return Published(model_id, report_id, url, not old_report, done, note)

    # -- items

    async def _find(self, kind: str, name: str) -> dict[str, Any] | None:
        token = ""
        for _ in range(200):
            query = {"continuationToken": token} if token else None
            page = (await self._ask("GET", FABRIC, f"/v1/workspaces/{self.workspace}/{kind}", params=query)).json()
            for item in page.get("value") or []:
                if str(item.get("displayName", "")).casefold() == name.casefold():
                    return item
            token = page.get("continuationToken") or ""
            if not token:
                return None
        raise FabricError("The workspace holds too many items to search.")

    async def _put(self, kind: str, name: str, parts: Mapping[str, bytes], old: Mapping[str, Any] | None, *, purge: bool = False) -> str:
        # .platform is left out: it holds the name, which the request gives, and a local id
        definition: dict[str, Any] = {
            "parts": [
                {"path": path, "payload": base64.b64encode(content).decode(), "payloadType": "InlineBase64"}
                for path, content in parts.items()
                if path != ".platform"
            ]
        }
        if sum(len(p["payload"]) for p in definition["parts"]) > MOST:
            raise FabricError("The report is larger than the 128 MB that Fabric takes. Make it with fewer rows.")
        home = f"/v1/workspaces/{self.workspace}/{kind}"
        if old:
            item = str(old["id"])
            body: dict[str, Any] = {"definition": definition}
            if purge:  # a changed table loses its rows, and the refresh that follows brings them back
                body["options"] = {"allowPurgeData": True}
            await self._long(await self._ask("POST", FABRIC, f"{home}/{_id(item)}/updateDefinition", json=body))
            return item
        body = {"displayName": name, "description": MARK, "definition": definition}
        made = await self._long(await self._ask("POST", FABRIC, home, json=body), result=True)
        return _id(str(made.get("id", "")))

    async def _long(self, reply: httpx.Response, result: bool = False) -> dict[str, Any]:
        """The answer, now or when the work that it started has ended."""
        if reply.status_code != 202:
            return reply.json() if reply.content else {}
        operation = _id(reply.headers.get("x-ms-operation-id", "") or reply.headers.get("location", "").rstrip("/").rsplit("/", 1)[-1])
        end, rest = time.monotonic() + self.wait, _seconds(reply, 5)
        while True:
            if time.monotonic() + rest > end:
                raise FabricError(f"Power BI is still working after {self.wait:.0f} seconds. Look in the workspace in a few minutes.")
            await self.pause(rest)
            reply = await self._ask("GET", FABRIC, f"/v1/operations/{operation}")
            state = reply.json()
            match state.get("status"):
                case "Succeeded":
                    return (await self._ask("GET", FABRIC, f"/v1/operations/{operation}/result")).json() if result else {}
                case "Failed":
                    raise FabricError(f"Power BI did not take the report. {self._why(state.get('error') or {})}")
            rest = _seconds(reply, 5)

    # -- data

    async def _refresh(self, model: str) -> tuple[bool, str]:
        """Load the data. The report is there already, so what goes wrong here is told and not raised."""
        path = f"/v1.0/myorg/groups/{self.workspace}/datasets/{model}/refreshes"
        try:
            before = await self._last(path)
            await self._ask("POST", POWER_BI, path, json={"notifyOption": "NoNotification"})
            end, rest = time.monotonic() + self.wait, 2.0
            while time.monotonic() + rest <= end:
                await self.pause(rest)
                rest = min(rest * 1.5, 20)
                last = await self._last(path)
                if not last or last.get("requestId") == before.get("requestId") or last.get("status") == "Unknown":
                    continue
                if last.get("status") == "Completed":
                    return True, ""
                return False, _refused(last)
            return False, "The data is still loading."
        except FabricError as exc:
            return False, f"The data is not loaded. {exc}"

    async def _last(self, path: str) -> dict[str, Any]:
        rows = (await self._ask("GET", POWER_BI, path, params={"$top": "1"})).json().get("value") or []
        return rows[0] if rows else {}

    # -- asking

    async def _token(self, api: str) -> str:
        held, until = self._tokens.get(api, ("", 0.0))
        if time.monotonic() < until:
            return held
        form = {"grant_type": "client_credentials", "client_id": self.client_id, "client_secret": self._secret, "scope": SCOPES[api]}
        reply = await self._send("POST", f"{LOGIN}/{self.tenant}/oauth2/v2.0/token", data=form)
        try:
            answer = reply.json()
        except ValueError:
            answer = {}
        if reply.status_code != 200 or not answer.get("access_token"):
            code = re.match(r"AADSTS\d+", str(answer.get("error_description", "")))
            why = code[0] if code else reply.status_code
            raise FabricError(f"Microsoft refused the sign-in ({why}). Check the tenant, the client id and the secret.")
        token = str(answer["access_token"])
        self._tokens[api] = (token, time.monotonic() + max(60, float(answer.get("expires_in", 3600)) - 300))
        return token

    async def _ask(self, method: str, api: str, path: str, **more: Any) -> httpx.Response:
        for turn in range(5):
            reply = await self._send(method, f"{api}{path}", headers={"Authorization": f"Bearer {await self._token(api)}"}, **more)
            if reply.status_code < 300:
                return reply
            if 300 <= reply.status_code < 400:
                raise FabricError("Power BI answered with a redirect, which Querion does not follow.")
            # a request that was refused for its rate has done nothing, so any kind may be sent again
            again = reply.status_code == 429 or (reply.status_code in (500, 502, 503, 504) and method == "GET")
            if not again or turn == 4:
                break
            await self.pause(min(_seconds(reply, 2.0 * 2**turn), 60))
        if reply.status_code in (401, 403):
            raise FabricError(f"Power BI refused the request ({reply.status_code}). {RIGHTS}")
        try:
            answer = reply.json()
        except ValueError:
            answer = {}
        raise FabricError(f"Power BI answered {reply.status_code}. {self._why(answer if isinstance(answer, dict) else {})}".strip())

    async def _send(self, method: str, url: str, **more: Any) -> httpx.Response:
        try:
            return await self._http.request(method, url, **more)
        except httpx.HTTPError as exc:
            # the cause is dropped, because the request inside it carries the token
            raise FabricError(f"There was no answer from {httpx.URL(url).host} ({type(exc).__name__}).") from None

    def _why(self, error: Mapping[str, Any]) -> str:
        """What the service says went wrong, on one line and without anything secret."""
        inner = error.get("error")
        error = inner if isinstance(inner, dict) else error
        found = [str(error.get("errorCode") or error.get("code") or ""), str(error.get("message") or "")]
        found += [str(d.get("message") or "") for d in error.get("moreDetails") or [] if isinstance(d, dict)][:3]
        said = " ".join(" ".join(f.split()) for f in found if f)[:600]
        for secret in (self._secret, *(t for t, _ in self._tokens.values())):
            said = said.replace(secret, "[hidden]")
        return said


def _parts(files: Mapping[str, bytes], folder: str) -> dict[str, bytes]:
    return {path.split(folder, 1)[1]: content for path, content in files.items() if folder in path and "/.pbi/" not in path}


def _on_model(pbir: bytes, model: str) -> bytes:
    """The report as Fabric wants it: joined to the model by its id and not by its folder."""
    held = json.loads(pbir)
    held["datasetReference"] = {"byConnection": {"connectionString": f"semanticmodelid={model}"}}
    return json.dumps(held, indent=2).encode()


def _id(value: str) -> str:
    if not _ID.fullmatch(value):
        raise FabricError("Power BI answered without the id that its documentation promises.")
    return value


def _seconds(reply: httpx.Response, otherwise: float) -> float:
    try:
        return min(max(0.0, float(reply.headers.get("retry-after", otherwise))), 120)
    except ValueError:
        return otherwise


def _refused(last: Mapping[str, Any]) -> str:
    try:
        code = str(json.loads(last.get("serviceExceptionJson") or "{}").get("errorCode") or "")
    except ValueError:
        code = ""
    code = re.sub(r"[^\w.]", "", code)[:80]
    if "Credentials" in code:
        what = "The report is there, but Power BI needs a sign-in for the source."
        return f"{what} Open the settings of the semantic model and add it under Data source credentials."
    what = f"The report is there, but its data did not load ({code or last.get('status')})."
    return f"{what} Open the refresh history of the semantic model to see why."
