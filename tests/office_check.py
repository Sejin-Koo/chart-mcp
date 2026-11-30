"""엑셀 원본 점검 — 75종을 소수 값으로 만들어 (1) XML 규칙 점검, (2) 마이크로소프트 Office 화면 변환(선택).

1.7.2(2026-11-30) 사고에서 나온 점검이다. openpyxl이 비워 둔 값을 Excel이 LibreOffice와 다르게 읽어
축 제목 겹침·범례 항목 목록·빈 막대가 LibreOffice 화면에서는 보이지 않았다. 그래서
  ① XML 규칙(키 없이 늘 돈다): 제목·범례 overlay 0, 원·도넛 밖 varyColors 0, 축 delete 명시,
     그림이 참조하는 수식 셀의 계산값(<v>), 막대 라벨 형식이 정수로 고정돼 소수를 잘라 먹지 않는지,
     투명 보조 계열의 이름이 비어 있는지
  ② Office 화면(OFFICE_RENDER_KEY가 있을 때): office-render-mcp로 쪽별 그림을 받아 9쪽씩 한눈 보기 판을 만든다 — 사람이 본다

사용: OPENPYXL_LXML=False python3 -I tests/office_check.py <결과 폴더> [--only C-12,A-08] [--no-office] [--scale 1.37]
  - OPENPYXL_LXML=False: 배포 환경(lxml 없음)과 같은 XML을 만든다(lxml이 있으면 이름공간을 요소마다 적어 규칙 점검이 달라진다)
  - 값 바꾸기: 예시의 series 값에 scale을 곱해 소수 둘째 자리로 — 정수만 있는 예시로는 라벨 자리 문제가 안 보인다
  - 결과: 폴더/report.json(규칙 위반 목록), 폴더/office_N/sheet_K.png(한눈 보기 판)
"""
from __future__ import annotations

import base64
import copy
import io
import json
import os
import re
import sys
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from openpyxl import Workbook  # noqa: E402

from chartkit import api  # noqa: E402
from chartkit.excel import build, finish  # noqa: E402

PIE = ("pieChart", "pie3DChart", "doughnutChart", "ofPieChart")
VARY = ("barChart", "bar3DChart", "lineChart", "line3DChart", "areaChart", "area3DChart", "scatterChart", "radarChart", "bubbleChart")
RENDER = "https://office-render-mcp.vercel.app/api/mcp?k="
PER_BOOK = 38  # 한 통합문서에 넣는 차트 수(Office 변환 3MB 한도 안)


def scaled(data, k):
    d = copy.deepcopy(data)
    if isinstance(d, dict):
        for s in d.get("series") or []:
            if isinstance(s, dict) and isinstance(s.get("values"), list):
                s["values"] = [round(v * k, 2) if isinstance(v, (int, float)) and not isinstance(v, bool) else v for v in s["values"]]
    return d


def lint(xlsx: bytes, sheet_names: list[str]) -> list[dict]:
    z = zipfile.ZipFile(io.BytesIO(xlsx))
    out = []
    # 시트 파일 ↔ 이름(openpyxl은 통합문서 순서대로 sheetN.xml)
    sheets = {f"xl/worksheets/sheet{i + 1}.xml": n for i, n in enumerate(sheet_names)}
    cells = {}
    for f, name in sheets.items():
        if f in z.namelist():
            x = z.read(f).decode("utf-8")
            for m in re.finditer(r'<c r="([A-Z]+\d+)"[^>]*>(.*?)</c>', x, re.S):
                cells[(name, m.group(1))] = m.group(2)
    # 그림 → 시트 대응(drawing rels)
    chart_sheet = {}
    for f, name in sheets.items():
        rel = f.replace("worksheets/", "worksheets/_rels/") + ".rels"
        if rel not in z.namelist():
            continue
        for d in re.findall(r'Target="(?:\.\./|/xl/)drawings/(drawing\d+\.xml)"', z.read(rel).decode()):
            drel = f"xl/drawings/_rels/{d}.rels"
            if drel in z.namelist():
                for c in re.findall(r'Target="(?:\.\./|/xl/)charts/(chart\d+\.xml)"', z.read(drel).decode()):
                    chart_sheet[c] = name
    for f in sorted(n for n in z.namelist() if re.match(r"xl/charts/chart\d+\.xml$", n)):
        x = z.read(f).decode("utf-8")
        where = chart_sheet.get(f.rsplit("/", 1)[1], "?")

        def bad(kind, detail=""):
            out.append({"sheet": where, "chart": f.rsplit("/", 1)[1], "kind": kind, "detail": detail})

        for t in re.findall(r"<(?:c:)?title>(.*?)</(?:c:)?title>", x, re.S):
            if not re.search(r'<(?:c:)?overlay val="0"', t):
                bad("title_overlay", "제목(차트·축)에 overlay 0이 없음 — Excel이 그림 위에 겹쳐 그림")
        for lg in re.findall(r"<(?:c:)?legend>(.*?)</(?:c:)?legend>", x, re.S):
            if not re.search(r'<(?:c:)?overlay val="0"', lg):
                bad("legend_overlay")
        for typ, body in re.findall(r"<(?:c:)?(\w+Chart)>(.*?)</(?:c:)?\1>", x, re.S):
            if typ in VARY and not re.search(r'<(?:c:)?varyColors val="0"', body):
                bad("vary_colors", typ)
        for ax, body in re.findall(r"<(?:c:)?(catAx|valAx|dateAx)>(.*?)</(?:c:)?\1>", x, re.S):
            if not re.search(r'<(?:c:)?delete val="[01]"', body):
                bad("axis_delete", ax)
        # 그림이 참조하는 셀 중 수식인데 계산값이 없는 것
        for ref in re.findall(r"<(?:c:)?f>'?([^'!<]+)'?!\$?([A-Z]+)\$?(\d+)(?::\$?([A-Z]+)\$?(\d+))?</(?:c:)?f>", x):
            sh, c1, r1, c2, r2 = ref
            c2, r2 = c2 or c1, r2 or r1
            if c1 != c2:
                continue
            for r in range(int(r1), int(r2) + 1):
                body = cells.get((sh, f"{c1}{r}"))
                if body and "<f>" in body and not re.search(r"<v>[^<]+</v>", body):
                    bad("formula_no_value", f"{sh}!{c1}{r}")
        # 투명 보조 계열(바닥 등)의 이름이 남으면 웹 Excel 범례에 글이 보인다(legendEntry 삭제를 따르지 않음)
        for ser in re.findall(r"<(?:c:)?ser>(.*?)</(?:c:)?ser>", x, re.S):
            mm = re.match(r'\s*<(?:c:)?idx[^>]*/>\s*<(?:c:)?order[^>]*/>\s*<(?:c:)?tx>((?:(?!</(?:c:)?tx>).)*)</(?:c:)?tx>\s*<(?:c:)?spPr>\s*<a:noFill', ser, re.S)
            if mm:
                nm = re.findall(r"<(?:c:)?v>([^<]*)</(?:c:)?v>", mm.group(1))
                if nm and nm[0].strip():
                    bad("hidden_series_name", nm[0])
        # 라벨 정수 고정: 계열 값에 소수가 있는데 라벨 형식이 #,##0
        for ser in re.findall(r"<(?:c:)?ser>(.*?)</(?:c:)?ser>", x, re.S):
            nf = re.search(r'<(?:c:)?dLbls>.*?<(?:c:)?numFmt formatCode="([^"]*)"', ser, re.S)
            tail = re.split(r"<(?:c:)?val>|<(?:c:)?yVal>", ser)[-1]
            vals = [float(v) for v in re.findall(r"<(?:c:)?v>(-?[\d.]+(?:E-?\d+)?)</(?:c:)?v>", tail)]
            m = re.search(r"<(?:c:)?f>'?([^'!<]+)'?!\$?([A-Z]+)\$?(\d+):\$?([A-Z]+)\$?(\d+)</(?:c:)?f>", tail)
            if not vals and m and m.group(2) == m.group(4):  # openpyxl 차트에는 값 캐시가 없어 시트 칸에서 읽는다
                for r in range(int(m.group(3)), int(m.group(5)) + 1):
                    v = re.search(r"<v>(-?[\d.]+(?:E-?\d+)?)</v>", cells.get((m.group(1), f"{m.group(2)}{r}"), ""))
                    if v:
                        vals.append(float(v.group(1)))
            if nf and vals and re.fullmatch(r"[+-]?#,##0(;.*)?", nf.group(1)) and any(abs(v - round(v)) > 1e-9 for v in vals):
                bad("label_integer", f"{nf.group(1)} — 값 예: {next(v for v in vals if abs(v - round(v)) > 1e-9)}")
    return out


def render(path: Path, out: Path, key: str, dpi=60):
    data = path.read_bytes()
    b64 = base64.b64encode(data).decode()
    got, total, start = [], None, 1
    out.mkdir(parents=True, exist_ok=True)
    while total is None or start <= total:
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": "render_office", "arguments": {"file_base64": b64, "filename": "f.xlsx", "pages": f"{start}-{start + 7}", "dpi": dpi}}}).encode()
        req = urllib.request.Request(RENDER + key, data=body, headers={"content-type": "application/json"})
        r = json.load(urllib.request.urlopen(req, timeout=180))["result"]
        texts = [c["text"] for c in r["content"] if c["type"] == "text"]
        if r.get("isError"):
            raise RuntimeError(texts[0][:300] if texts else "render 오류")
        meta = json.loads(texts[0])
        total = meta["pdf_pages"]
        pages = iter(meta["shown_pages"])
        for c in r["content"]:
            if c["type"] == "image":
                f = out / f"p{next(pages)}.png"
                f.write_bytes(base64.b64decode(c["data"]))
                got.append(f)
        start += 8
    from PIL import Image
    sheets = []
    for k in range(0, len(got), 9):
        ims = [Image.open(f).convert("RGB") for f in got[k:k + 9]]
        w, h = max(i.width for i in ims), max(i.height for i in ims)
        cols = 3 if len(ims) > 4 else 2 if len(ims) > 1 else 1
        rows = (len(ims) + cols - 1) // cols
        sh = Image.new("RGB", (cols * w + (cols - 1) * 8, rows * h + (rows - 1) * 8), (160, 160, 160))
        for j, im in enumerate(ims):
            sh.paste(im, ((j % cols) * (w + 8), (j // cols) * (h + 8)))
        f = out / f"sheet_{k // 9 + 1}.png"
        sh.save(f)
        sheets.append(str(f))
    return {"pages": total, "sheets": sheets}


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        sys.exit(2)
    out = Path(args[0])
    out.mkdir(parents=True, exist_ok=True)
    only = set(args[args.index("--only") + 1].split(",")) if "--only" in args else None
    k = float(args[args.index("--scale") + 1]) if "--scale" in args else 1.37
    office = "--no-office" not in args and os.environ.get("OFFICE_RENDER_KEY")
    cat = [e for e in api.catalog() if not only or e["code"] in only]
    report = {"scale": k, "lint": [], "errors": [], "office": []}
    for part in range(0, len(cat), PER_BOOK):
        wb = Workbook()
        wb.remove(wb.active)
        names = []
        for e in cat[part:part + PER_BOOK]:
            ex = e["example"]
            try:
                r = api.draw(ex["type"], scaled(ex.get("data"), k), title=e["code"] + " " + e["name"], unit=ex.get("unit"), options=ex.get("options"))
                build(r, wb=wb, sheet=e["code"])
                names.append(e["code"])
            except Exception as x:  # noqa: BLE001
                report["errors"].append({"code": e["code"], "error": repr(x)[:300]})
        bio = io.BytesIO()
        wb.save(bio)
        x = finish(bio.getvalue(), wb)
        p = out / f"book_{part // PER_BOOK + 1}.xlsx"
        p.write_bytes(x)
        report["lint"] += lint(x, names)
        if office:
            try:
                report["office"].append({"book": p.name, **render(p, out / f"office_{part // PER_BOOK + 1}", office)})
            except Exception as e_:  # noqa: BLE001
                report["office"].append({"book": p.name, "skipped": f"{type(e_).__name__}: {str(e_)[:200]}"})
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    kinds = {}
    for v in report["lint"]:
        kinds[v["kind"]] = kinds.get(v["kind"], 0) + 1
    print(json.dumps({"charts": len(cat), "lint": kinds, "errors": len(report["errors"]),
                      "office": [o.get("sheets") or o.get("skipped") for o in report["office"]] if office else "건너뜀(OFFICE_RENDER_KEY 없음)"},
                     ensure_ascii=False))
    sys.exit(1 if report["lint"] or report["errors"] else 0)


if __name__ == "__main__":
    main()
