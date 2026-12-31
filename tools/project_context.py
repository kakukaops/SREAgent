"""Read the SREAgent topic map and current decisions without loading historical logs."""
import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import unquote
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
MAP = ROOT / "docs/system/modules.html"
SOURCES = ROOT / "docs/references/ascend"
ROUTES = ("cluster_inspection", "step_trace")


def local(base, ref):
    path, _, anchor = unquote(ref).partition("#")
    target = (base.parent / path).resolve() if path else base
    target.relative_to(ROOT)
    return target, anchor


def current(route):
    page = ROOT / "modules" / route / "docs/research-status.html"
    chunks = re.findall(r'<(aside|div)\b[^>]* id="current"[^>]*>(.*?)</\1>', page.read_text(), re.S)
    if len(chunks) != 1:
        raise ValueError(f"{route} needs exactly one #current")
    return " ".join(re.sub("<[^>]+>", " ", chunks[0][1]).split())


def topics():
    text = MAP.read_text()
    # The topic table uses a small XML-compatible subset of HTML.
    table = text.split('<section id="context">', 1)[-1].partition('<table>')[2].partition('</table>')[0]
    entries = {}
    for row in ET.fromstring("<table>"+table+"</table>").iter("tr"):
        key = row.get("data-topic")
        if not key:
            continue
        if key in entries or not row.findall(".//a"):
            raise ValueError(f"duplicate or empty topic: {key}")
        entries[key] = (row.findtext("th"), [(a.text, *local(MAP, a.get("href"))) for a in row.iter("a")])
    if not entries or 'id="context"' not in text:
        raise ValueError("missing topic map")
    return entries


def check(entries, git):
    files = {MAP, ROOT/"AGENTS.md", Path(__file__).resolve(), ROOT/"README.md"}
    errors = []
    for key, (_, links) in entries.items():
        for _, path, anchor in links:
            files.add(path)
            if not path.is_file():
                errors.append(f"{key} 缺文件 {path.relative_to(ROOT)}")
            elif anchor and path.read_text().count(f'id="{anchor}"') != 1:
                errors.append(f"{key} 锚点不存在或不唯一 {path.relative_to(ROOT)}#{anchor}")
            if key != "history" and path.is_relative_to(ROOT/"archive"):
                errors.append(f"{key} 混入历史入口 {path.relative_to(ROOT)}")
    hashes = (SOURCES/"SHA256SUMS").read_text().splitlines()
    for line in hashes:
        digest, name = line.split(maxsplit=1)
        path, _ = local(SOURCES/"SHA256SUMS", name)
        files.add(path)
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            errors.append(f"原件缺失或校验不符 {name}")
    # Compare generated material without running its writer or touching live systems.
    sys.path.insert(0, str(ROOT))
    from modules.cluster_inspection.lab import detection_manual, domain_matrix, inspection_scope
    from modules.cluster_inspection.src.service import TOOLS
    matrix = ROOT/"modules/cluster_inspection/docs/domain-matrix.html"
    if not detection_manual.OUTPUT.exists() or detection_manual.render() != detection_manual.OUTPUT.read_text():
        errors.append("检测算法手册已过期，请核对 modules.cluster_inspection.lab.detection_manual")
    if domain_matrix.render() != matrix.read_text():
        errors.append("领域矩阵已过期，请核对 modules.cluster_inspection.lab.domain_matrix")
    if inspection_scope.render() not in inspection_scope.BRIEF.read_text():
        errors.append("开发规模清单已过期，请核对 modules.cluster_inspection.lab.inspection_scope")
    doc = (ROOT/"modules/cluster_inspection/docs/tools.html").read_text()
    names = re.findall(r'<tr><td>([a-z_]+)</td>', doc.partition('id="use"')[2].partition("</table>")[0])
    bridge = (ROOT/"modules/assistant/src/nightingale/sre_tool_source.go").read_text()
    if set(names) != TOOLS or len(names) != len(TOOLS) or any(f'Name: "{n}"' not in bridge for n in TOOLS):
        errors.append("巡检工具名与 tools.html 或 Go 注册不一致")
    print(f"主题 {len(entries)}，入口及原件 {len(files)}，原件校验 {len(hashes)}，巡检工具 {len(TOOLS)}")
    if git:
        paths = sorted(str(p.relative_to(ROOT)) for p in files)
        def run(*args):
            return set(subprocess.check_output(["git", *args, "--", *paths], cwd=ROOT).decode().strip("\0").split("\0"))-{""}
        missing = set(paths)-run("ls-tree", "-r", "-z", "--name-only", "HEAD")
        changed = run("diff", "--name-only", "-z", "HEAD")-missing
        for note, pending in (("HEAD 中没有", missing), ("与 HEAD 不同", changed)):
            if pending:
                errors.append(f"{note} {len(pending)} 个关键文件\n  "+"\n  ".join(sorted(pending)))
    print("\n".join(errors) if errors else "检查通过。语义、现场证据和实际运行版本需另行核实。")
    return int(bool(errors))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("topic", nargs="?", help="主题名或索引关键词")
    parser.add_argument("--check", action="store_true", help="核对入口、原件、工具及生成内容")
    parser.add_argument("--git", action="store_true", help="额外核对关键文件与本地 HEAD 的差异")
    args = parser.parse_args()
    entries = topics()
    for route in ROUTES:
        print(f"[{route}] {current(route)}")
    if args.check or args.git:
        return check(entries, args.git)
    if not args.topic:
        print("主题："+" · ".join(f"{k} {label}" for k, (label, _) in entries.items()))
        print("按需执行 python3 -B tools/project_context.py 主题名。历史资料只作追溯。")
        return 0
    keyword = args.topic.casefold()
    matches = [k for k, (title, links) in entries.items() if keyword in
               (" ".join([k, title]+[f"{name} {path.relative_to(ROOT)}" for name, path, _ in links])).casefold()]
    if not matches:
        print("索引没有匹配项。请检索 modules、docs/references 与 docs/system；历史材料另查 archive。")
        return 1
    for key in ([keyword] if keyword in entries else matches):
        title, links = entries[key]
        print(f"\n[{key}] {title}")
        for name, path, anchor in links:
            print(f"  {name}  {path.relative_to(ROOT)}"+("#"+anchor if anchor else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
