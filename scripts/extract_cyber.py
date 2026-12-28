"""从 AI 信源索引按标题提取网络安全相关文章。"""

import re
from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "raw_data" / "Scout_AI采集资料索引.xlsx"
OUTPUT = ROOT / "output" / "cybersecurity_articles.md"
COLUMNS = ["编号", "原文发布日期", "发布方／节目", "标题"]
PATTERN = r"\bcyber|\bsecurity\b|\bhack|\bvulnerability|\bmalware|\bexploit|网络安全|网安|安全|漏洞|黑客"


def markdown_row(values):
    cells = []
    for value in values:
        text = str(value).replace("\\", "\\\\").replace("|", r"\|")
        cells.append("<br>".join(text.splitlines()))
    return "| " + " | ".join(cells) + " |"


def main():
    articles = pd.read_excel(
        SOURCE, sheet_name="AI 信源索引", engine="openpyxl",
        usecols=COLUMNS, keep_default_na=False,
    )
    articles["原文发布日期"] = pd.to_datetime(articles["原文发布日期"])
    matches = articles["标题"].str.contains(PATTERN, flags=re.IGNORECASE, na=False)
    result = articles.loc[matches, COLUMNS].sort_values(
        "原文发布日期", ascending=False, kind="stable", na_position="last"
    )
    result["原文发布日期"] = result["原文发布日期"].dt.strftime("%Y-%m-%d").fillna("")

    lines = [markdown_row(COLUMNS), markdown_row(["---"] * len(COLUMNS))]
    lines.extend(markdown_row(row) for row in result.itertuples(index=False, name=None))
    markdown = "\n".join(lines) + "\n"
    OUTPUT.parent.mkdir(exist_ok=True)
    OUTPUT.write_text(markdown, encoding="utf-8")
    print(markdown, end="")


if __name__ == "__main__":
    main()
