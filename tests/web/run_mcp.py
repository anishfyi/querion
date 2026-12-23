"""Starts `querion mcp` with the invented shop in place of a database, and scripted words in place of a model."""

import asyncio
import sys

import querion.app
from querion import mcp_server, sources

from .stand import Stand

sources.KINDS["sqlite"] = "tests.web.stand:Shop"


async def open_stand(config):
    print("a stray line that must not reach the protocol")
    app = Stand(config)
    await app.library.open()
    return app


if __name__ == "__main__":
    querion.app.Querion.open = open_stand
    sys.exit(asyncio.run(mcp_server.main(sys.argv[1], tools="--tools" in sys.argv)))
