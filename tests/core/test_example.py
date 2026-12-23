"""The settings that people copy have to work."""
import re
from pathlib import Path
from types import SimpleNamespace

from querion.config import Config, Limits
from querion.guard.access import Access
from querion.library import Library
from querion.mind.schedule import Scheduler
from querion.sources.base import ColumnInfo, TableInfo
from querion.types import Person

ROOT = Path(__file__).parents[2]


def test_the_example_settings_load_and_use_only_names_from_the_example_env(monkeypatch):
    text = (ROOT / "querion.example.yaml").read_text()
    offered = dict(re.findall(r"^([A-Z_]+)=(.*)$", (ROOT / ".env.example").read_text(), re.M))
    used = set(re.findall(r"^[^#\n]*\$\{(\w+)\}", text, re.M))
    assert used <= set(offered)
    for name in used:
        monkeypatch.setenv(name, offered[name] or "x")
    config = Config.load(ROOT / "querion.example.yaml")
    assert config.company == "Example Textiles" and config.limits == Limits()
    assert Library(config).shelves["shop"].source.kind == "postgres"
    customers = TableInfo("customers", [ColumnInfo("id", "int"), ColumnInfo("phone", "text")])
    assert Access.of(Person("slack", "U1", "", "member"), config).hidden("shop", customers) == ["phone"]
    item = Scheduler(SimpleNamespace(config=config, store=object()), None)._fixed(config.schedules[0])
    assert not item.problem and item.cron == "0 9 * * mon" and (item.channel, item.to) == ("slack", "#sales")
