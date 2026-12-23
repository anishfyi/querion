"""What Querion says about how far each kind of file was tested."""

import subprocess
import sys

from querion.outputs import PROOF


def test_the_proof_lines_say_what_was_not_tried():
    assert list(PROOF) == ["slides", "excel", "dashboard", "powerbi", "chart"]
    assert all(line and not line.endswith(".") for line in PROOF.values())
    assert "don't open it in PowerPoint" in PROOF["slides"] and "don't open it in Excel" in PROOF["excel"]
    assert "not yet opened in Power BI Desktop" in PROOF["powerbi"]


def test_the_package_loads_no_writer_until_it_is_asked():
    code = "import sys, querion.outputs; assert not {'pptx', 'xlsxwriter', 'sqlglot'} & set(sys.modules)"
    subprocess.run([sys.executable, "-c", code], check=True)
