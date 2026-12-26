"""An embed reports the height of what it shows, not of its frame.

The height script measured the root element too, which is never shorter
than the frame's viewport. A frame could grow but never shrink: a ten-row
table in the report preview's 640px frame reported 640 and left about
150px of blank page under it (2026-12-26, Newsrooms by county).
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "static" / "js"
SCRIPT = STATIC / "datadesk-embed-height.js"


def reported(body, viewport):
    node = shutil.which("node")
    if node is None:
        pytest.skip("no node to run the script with")
    harness = f"""
    const sent = [];
    global.window = {{
      parent: {{ postMessage: (m) => sent.push(m.height) }},
      addEventListener() {{}},
    }};
    global.document = {{
      body: {{ scrollHeight: {body}, offsetHeight: {body} }},
      documentElement: {{
        clientHeight: {viewport}, scrollHeight: {max(body, viewport)},
        offsetHeight: {body},
      }},
    }};
    {SCRIPT.read_text()}
    console.log(JSON.stringify(sent));
    """
    out = subprocess.run([node, "-e", harness], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_a_short_embed_in_a_tall_frame_reports_its_content():
    assert reported(body=487, viewport=640) == [487]


def test_a_tall_embed_still_reports_all_of_it():
    assert reported(body=1017, viewport=640) == [1017]
