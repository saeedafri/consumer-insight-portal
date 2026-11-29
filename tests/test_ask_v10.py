"""scripts/ask_v10.py read_questions: the Colab writer's lines are read on the Mac whatever their layout. The first run
(29 Nov 2026) kept 5 of 3,193 survey questions because only "1. [plain] q" was read; this fails if a layout is lost again."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from ask_v10 import read_questions  # noqa: E402

WRITTEN = """Here are the questions:
1. [plain] Which stores did shoppers visit most?
2. **[Short]** stores shopped past month
- NAMED: share who shopped at Costco
[casual] 4. wich stores ppl went to
5. (period) Walmart shoppers over time
6. Target shoppers by income (group)
**Group questions (4):**
7. Costco shoppers by age
Short-term spending plans of Gen Z
Note: no figures were invented.
8. "Quoted question about Walmart?"
"""


def test_every_layout_is_read():
    assert read_questions(WRITTEN) == [
        ("plain", "Which stores did shoppers visit most?"), ("short", "stores shopped past month"),
        ("named", "share who shopped at Costco"), ("casual", "wich stores ppl went to"),
        ("period", "Walmart shoppers over time"), ("group", "Target shoppers by income"),
        ("group", "Costco shoppers by age"), ("group", "Quoted question about Walmart?")]


def test_untagged_lines_have_no_style():
    assert read_questions("1. What was Walmart's revenue in 2025?\n2. Amazon stock price") == [
        (None, "What was Walmart's revenue in 2025?"), (None, "Amazon stock price")]
