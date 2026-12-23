"""Publishing, against a local stand-in for Microsoft that follows its documentation:
the Entra sign-in, the Fabric REST API (items, long-running operations) and the Power BI refresh."""

import base64
import json
import re
from urllib.parse import parse_qs

import httpx
import pytest

from querion.outputs import powerbi
from querion.outputs.pbi import fabric
from querion.testing import sample_report

TENANT, CLIENT = "contoso.onmicrosoft.com", "11111111-2222-3333-4444-555555555555"
SECRET, SPACE = "the~secret.of-the-app", "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
KINDS = {"semanticModels": "SemanticModel", "reports": "Report"}


class Microsoft:
    """What the documentation says, and nothing more. Set `later` for the answers that come with 202."""

    def __init__(self, later=False):
        self.later, self.items, self.operations, self.refreshes = later, {"semanticModels": [], "reports": []}, {}, []
        self.seen, self.waits, self.faults, self.count = [], [], [], 0
        self.fails = self.refresh_ends = None

    def new_id(self):
        self.count += 1
        return f"00000000-0000-0000-0000-{self.count:012d}"

    def item(self, kind, name, description=""):
        self.items[kind].append({"id": self.new_id(), "displayName": name, "description": description, "type": KINDS[kind], "parts": None})
        return self.items[kind][-1]

    async def pause(self, seconds):
        self.waits.append(seconds)

    def __call__(self, request):
        self.seen.append(request)
        if self.faults and (answer := self.faults[0](request)):
            self.faults.pop(0)
            return answer
        if request.url.host == "login.microsoftonline.com":
            return self.sign_in(request)
        audience = "fabric" if request.url.host == "api.fabric.microsoft.com" else "powerbi"
        if request.headers["authorization"] != f"Bearer token-for-{audience}":
            return httpx.Response(401, json={"errorCode": "Unauthorized", "message": "no"})
        path, body = request.url.path, json.loads(request.content or b"null")
        if audience == "powerbi":
            return self.refresh(request, path, body)
        if hit := re.fullmatch(r"/v1/operations/([\w-]+)(/result)?", path):
            return self.operation(hit[1], bool(hit[2]))
        hit = re.fullmatch(rf"/v1/workspaces/{SPACE}/(semanticModels|reports)(?:/([\w-]+)/updateDefinition)?", path)
        if not hit:
            return httpx.Response(404, json={"errorCode": "EntityNotFound", "message": path})
        if request.method == "GET":
            return self.page(hit[1], request.url.params.get("continuationToken"))
        return self.write(hit[1], hit[2], body)

    def sign_in(self, request):
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        assert request.url.path == f"/{TENANT}/oauth2/v2.0/token" and form["grant_type"] == "client_credentials"
        if form["client_secret"] != SECRET:
            why = f"AADSTS7000215: Invalid client secret provided: '{form['client_secret']}'."
            return httpx.Response(401, json={"error": "invalid_client", "error_description": why})
        audience = {
            "https://api.fabric.microsoft.com/.default": "fabric",
            "https://analysis.windows.net/powerbi/api/.default": "powerbi",
        }[form["scope"]]
        return httpx.Response(200, json={"token_type": "Bearer", "expires_in": 3599, "access_token": f"token-for-{audience}"})

    def page(self, kind, token):
        """Two items at a time, so that the reader has to follow the token."""
        start = int(token or 0)
        rows = [{k: v for k, v in one.items() if k != "parts"} for one in self.items[kind]]
        more = str(start + 2) if len(rows) > start + 2 else None
        return httpx.Response(200, json={"value": rows[start : start + 2], "continuationToken": more, "continuationUri": None})

    def write(self, kind, item, body):
        parts = {p["path"]: base64.b64decode(p["payload"], validate=True) for p in body["definition"]["parts"]}
        assert all(p["payloadType"] == "InlineBase64" for p in body["definition"]["parts"]) and len(json.dumps(body)) < 128 * 1024 * 1024
        needed = "definition.pbism" if kind == "semanticModels" else "definition.pbir"
        if needed not in parts or not any(p.startswith("definition/") for p in parts):
            return httpx.Response(400, json={"errorCode": "InvalidDefinitionParts", "message": "a part is missing"})
        if kind == "reports":
            joined = json.loads(parts[needed])["datasetReference"]["byConnection"]["connectionString"]
            assert joined.removeprefix("semanticmodelid=") in [m["id"] for m in self.items["semanticModels"]]
        if item:
            held = next(i for i in self.items[kind] if i["id"] == item)
        elif any(i["displayName"] == body["displayName"] for i in self.items[kind]):
            return httpx.Response(409, json={"errorCode": "ItemDisplayNameAlreadyInUse", "message": "taken"})
        else:
            held = self.item(kind, body["displayName"], body["description"])
        held["parts"], held["options"] = parts, body.get("options")
        shown = {k: v for k, v in held.items() if k not in ("parts", "options")}
        if not self.later:
            return httpx.Response(200 if item else 201, json=None if item else shown, content=b"" if item else None)
        name = self.new_id()
        self.operations[name] = {"left": 2, "result": shown}
        home = f"https://api.fabric.microsoft.com/v1/operations/{name}"
        return httpx.Response(202, headers={"Location": home, "x-ms-operation-id": name, "Retry-After": "30"})

    def operation(self, name, result):
        held = self.operations[name]
        if result:
            return httpx.Response(200, json=held["result"])
        held["left"] -= 1
        if held["left"]:
            return httpx.Response(200, json={"status": "Running", "percentComplete": 50}, headers={"Retry-After": "7"})
        if self.fails:
            return httpx.Response(200, json={"status": "Failed", "error": self.fails})
        return httpx.Response(200, json={"status": "Succeeded", "percentComplete": 100, "error": None})

    def refresh(self, request, path, body):
        assert re.fullmatch(rf"/v1\.0/myorg/groups/{SPACE}/datasets/[\w-]+/refreshes", path)
        if request.method == "POST":
            assert body == {"notifyOption": "NoNotification"}
            self.refreshes.insert(0, {"requestId": self.new_id(), "refreshType": "ViaApi", "status": "Unknown", "asked": 0})
            return httpx.Response(202)
        for one in self.refreshes[:1]:
            one["asked"] += 1
            if one["asked"] > 2 and one["status"] == "Unknown":
                one |= self.refresh_ends or {"status": "Completed"}
        return httpx.Response(200, json={"value": self.refreshes[:1]})


@pytest.fixture
def project(tmp_path):
    return powerbi.read(powerbi.build(sample_report(), tmp_path))


def workspace(there, **more):
    client = httpx.AsyncClient(transport=httpx.MockTransport(there))
    made = fabric.Workspace(more.pop("tenant", TENANT), CLIENT, more.pop("secret", SECRET), SPACE, client=client, **more)
    made.pause = there.pause
    return made


@pytest.mark.parametrize("later", [False, True], ids=["at once", "as a long-running operation"])
async def test_a_new_report_goes_up_with_its_model_and_its_data(project, later):
    there = Microsoft(later)
    async with workspace(there) as space:
        done = await space.publish(project)
    model, report = there.items["semanticModels"][0], there.items["reports"][0]
    assert (done.model, done.report, done.created, done.refreshed, done.note) == (model["id"], report["id"], True, True, "")
    assert done.url == f"https://app.powerbi.com/groups/{SPACE}/reports/{report['id']}"
    assert model["displayName"] == report["displayName"] == "Weekly revenue" and report["description"] == "Made by Querion."
    assert "definition/model.tmdl" in model["parts"] and "definition/report.json" in report["parts"]
    assert ".platform" not in report["parts"] and any(p.startswith("StaticResources/") for p in report["parts"])
    if later:
        assert there.waits[:2] == [30, 7]  # as long as Microsoft asked


async def test_the_same_report_again_replaces_the_one_from_before(project):
    there = Microsoft()
    for i in range(3):  # so that the item is on the second page
        there.item("reports", f"Other {i}")
        there.item("semanticModels", f"Other {i}")
    async with workspace(there) as space:
        first = await space.publish(project)
        again = await space.publish(project)
    assert first.created and not again.created and (again.model, again.report) == (first.model, first.report)
    assert len(there.items["reports"]) == len(there.items["semanticModels"]) == 4
    assert there.items["semanticModels"][-1]["options"] == {"allowPurgeData": True}


async def test_what_somebody_else_made_is_left_alone(project):
    there = Microsoft()
    there.item("reports", "weekly REVENUE", "The board looks at this one")
    async with workspace(there) as space:
        with pytest.raises(powerbi.FabricError, match="did not make"):
            await space.publish(project)
        assert not there.items["semanticModels"] and there.items["reports"][0]["parts"] is None
        assert (await space.publish(project, name="Revenue by Querion")).created
        assert not (await space.publish(project, replace=True)).created


async def test_a_busy_service_is_asked_again_after_the_time_it_gives(project):
    there = Microsoft()
    there.faults = [
        lambda r: httpx.Response(429, headers={"Retry-After": "11"}) if r.method == "POST" and r.url.path.endswith("/reports") else None,
        lambda r: httpx.Response(503) if r.method == "GET" and "/refreshes" in r.url.path else None,
    ]
    async with workspace(there) as space:
        assert (await space.publish(project)).refreshed
    assert 11 in there.waits and len(there.items["reports"]) == 1


async def test_a_write_that_broke_is_not_sent_twice(project):
    there = Microsoft()
    there.faults = [
        lambda r: httpx.Response(500, json={"errorCode": "Unknown"}) if r.method == "POST" and "semanticModels" in r.url.path else None
    ]
    async with workspace(there) as space:
        with pytest.raises(powerbi.FabricError, match="answered 500"):
            await space.publish(project)
    assert len([r for r in there.seen if r.method == "POST" and "semanticModels" in r.url.path]) == 1


async def test_a_report_that_is_refused_says_why_on_one_line(project):
    there = Microsoft(later=True)
    there.fails = {
        "errorCode": "Workload_FailedToParseFile",
        "message": f"Can't read\nthe file {SECRET}",
        "moreDetails": [{"errorCode": "x", "message": "Line 3"}],
    }
    async with workspace(there) as space:
        with pytest.raises(powerbi.FabricError) as caught:
            await space.publish(project)
    assert str(caught.value) == "Power BI did not take the report. Workload_FailedToParseFile Can't read the file [hidden] Line 3"


async def test_waiting_has_an_end(project):
    there = Microsoft(later=True)
    async with workspace(there, wait=20) as space:
        with pytest.raises(powerbi.FabricError, match="still working after 20 seconds"):
            await space.publish(project)
    assert there.waits == []


async def test_a_wrong_secret_is_never_repeated(project):
    async with workspace(Microsoft(), secret="wrong-secret") as space:
        with pytest.raises(powerbi.FabricError) as caught:
            await space.publish(project)
        assert "AADSTS7000215" in str(caught.value) and "wrong-secret" not in str(caught.value) and "wrong-secret" not in repr(space)


@pytest.mark.parametrize("status", [401, 403])
async def test_missing_rights_name_the_two_settings_to_change(project, status):
    there = Microsoft()
    there.faults = [lambda r: httpx.Response(status, json={"errorCode": "x"}) if "fabric" in r.url.host else None]
    async with workspace(there) as space:
        with pytest.raises(powerbi.FabricError, match="service principals.*Contributor"):
            await space.publish(project)


@pytest.mark.parametrize("host", ["login.microsoftonline.com", "api.fabric.microsoft.com"])
async def test_a_redirect_gets_no_token_and_no_secret(project, host):
    there = Microsoft()
    there.faults = [lambda r: httpx.Response(307, headers={"Location": "https://evil.example/"}) if r.url.host == host else None]
    async with workspace(there) as space:
        with pytest.raises(powerbi.FabricError, match=r"redirect|sign-in \(307\)"):
            await space.publish(project)
    assert {r.url.host for r in there.seen} <= {"login.microsoftonline.com", "api.fabric.microsoft.com"}


async def test_the_secret_goes_to_the_sign_in_only(project):
    there = Microsoft()
    async with workspace(there) as space:
        await space.publish(project)
    for request in there.seen:
        assert (SECRET.encode() in request.content) == (request.url.host == "login.microsoftonline.com")
        assert SECRET not in str(request.url) and request.url.scheme == "https"
    assert len([r for r in there.seen if r.url.host == "login.microsoftonline.com"]) == 2  # one token for each API


async def test_no_answer_hides_the_request(project):
    def broken(request):
        raise httpx.ConnectError(f"no route for {request.headers}", request=request)

    async with fabric.Workspace(TENANT, CLIENT, SECRET, SPACE, client=httpx.AsyncClient(transport=httpx.MockTransport(broken))) as space:
        with pytest.raises(powerbi.FabricError) as caught:
            await space.publish(project)
    assert str(caught.value) == "There was no answer from login.microsoftonline.com (ConnectError)." and caught.value.__cause__ is None


@pytest.mark.parametrize(
    "ends, words",
    [
        (
            {"status": "Failed", "serviceExceptionJson": '{"errorCode":"ModelRefreshFailed_CredentialsNotSpecified"}'},
            "needs a sign-in for the source",
        ),
        ({"status": "Failed", "serviceExceptionJson": '{"errorCode":"ModelRefresh_ShortMessage_ProcessingError"}'}, "ProcessingError"),
        ({"status": "Disabled"}, "Disabled"),
    ],
)
async def test_data_that_does_not_load_is_told_and_the_report_stays(project, ends, words):
    there = Microsoft()
    there.refresh_ends = ends
    async with workspace(there) as space:
        done = await space.publish(project)
    assert done.created and not done.refreshed and words in done.note


async def test_without_a_refresh_the_data_api_is_not_asked(project):
    there = Microsoft()
    async with workspace(there) as space:
        done = await space.publish(project, refresh=False)
    assert not done.refreshed and "Refresh the model" in done.note
    assert not [r for r in there.seen if r.url.host == "api.powerbi.com"]


@pytest.mark.parametrize(
    "tenant, client, space, words",
    [
        ("../evil", CLIENT, SPACE, "tenant"),
        (TENANT, "my app", SPACE, "client id"),
        (TENANT, CLIENT, "Sales team", "workspace"),
        (TENANT, CLIENT, f"{SPACE}/../x", "workspace"),
    ],
)
def test_settings_that_are_not_ids_are_refused_before_anything_is_sent(tenant, client, space, words):
    with pytest.raises(powerbi.FabricError, match=words):
        fabric.Workspace(tenant, client, SECRET, space)


async def test_publish_takes_what_build_returned(tmp_path, monkeypatch):
    there, client = Microsoft(), httpx.AsyncClient
    monkeypatch.setattr(fabric.httpx, "AsyncClient", lambda **more: client(transport=httpx.MockTransport(there), **more))
    monkeypatch.setattr(fabric.asyncio, "sleep", there.pause)
    file = powerbi.build(sample_report(), tmp_path)
    done = await powerbi.publish(file, tenant=TENANT, client_id=CLIENT, client_secret=SECRET, workspace=SPACE, name="Shop")
    assert done.created and done.refreshed and there.items["reports"][0]["displayName"] == "Shop"


async def test_a_file_that_is_no_project_is_refused():
    async with workspace(Microsoft()) as space:
        with pytest.raises(powerbi.FabricError, match="not a project"):
            await space.publish({"notes.txt": b"hello"})
