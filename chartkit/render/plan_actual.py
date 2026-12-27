"""계획(목표) 대비 실적 — 월별 겹친 막대 + 누계 꺾은선(2026-12-14 사용자 지정 형식, P-01).

월별(위 칸)
- 계획은 넓은 회색 막대, 실적은 그 안의 좁은 막대. 달성률 100% 이상인 달의 실적은 주황, 미만은 남색.
- 막대 위(계획·실적 중 높은 쪽 위)에 윗줄 실적, 아랫줄 달성률(%).
누계(아래 칸)
- 누계 계획은 회색 점선(모든 달), 누계 실적은 남색 실선(기준월까지).
- 기준월(마지막 실적 달) 위에 누계 실적·누계 달성률(실적 선과 같은 남색), 점 아래에 '연간 계획 대비 ○○%'.
- 마지막 달(기준월보다 뒤일 때) 누계 계획 점 위에 연간 누계 계획.
기준월은 실적이 있는 마지막 달이 기본이다(data.base로 지정 가능). 기준월 뒤 실적은 쓰지 않는다.
"""
from __future__ import annotations

import numpy as np

from .. import style as st
from ..core import Result, axis_unit, figure, legend_top, num_formatter, put_title, style_axes, to_png, top_for
from ..errors import ChartInputError, as_dict, as_list, as_number, need
from .common import decimals_of

PLAN_BAR = "#BFBFBF"      # 월 계획 막대(눈금선 D9D9D9보다 진하게)
PLAN_LINE = "#7F7F7F"     # 누계 계획 점선
EXAMPLE = {"categories": ["1월", "2월", "3월", "4월", "5월", "6월", "7월", "8월", "9월", "10월", "11월", "12월"],
           "plan": [40, 42, 45, 48, 50, 52, 50, 48, 52, 55, 58, 65],
           "actual": [38, 44, 41, 50, 47, 55, 52, 45, 54, 57, 53, None]}


def _inputs(args):
    cats = args.get("categories", args.get("months", args.get("x")))
    plan, actual = args.get("plan"), args.get("actual")
    if plan is None and args.get("series") is not None:  # series=[계획, 실적] 꼴도 받는다
        ss = as_list(args.get("series"), "series")
        need(len(ss) >= 2, "series로 줄 때는 [계획, 실적] 두 계열이 필요합니다", example=EXAMPLE)
        plan = as_dict(ss[0], "series[0]").get("values", as_dict(ss[0], "series[0]").get("data"))
        actual = as_dict(ss[1], "series[1]").get("values", as_dict(ss[1], "series[1]").get("data"))
    need(cats is not None and plan is not None, "categories(월)·plan(계획)·actual(실적)이 필요합니다", example=EXAMPLE)
    cats = [str(c) for c in as_list(cats, "categories")]
    n = len(cats)
    need(n >= 2, "categories(월)가 2개 이상 필요합니다", example=EXAMPLE)
    plan = [as_number(v, f"plan[{i}]") for i, v in enumerate(as_list(plan, "plan"))]
    actual = [as_number(v, f"actual[{i}]") for i, v in enumerate(as_list(actual if actual is not None else [], "actual"))]
    if len(plan) != n:
        raise ChartInputError(f"plan 값 개수 {len(plan)}가 categories 개수 {n}와 다릅니다", hint="달마다 계획을 하나씩 넣으세요", example=EXAMPLE)
    need(all(v is not None for v in plan), "plan(계획)에 빈 달이 있습니다 — 계획은 모든 달에 넣으세요", example=EXAMPLE)
    if len(actual) > n:
        raise ChartInputError(f"actual 값 개수 {len(actual)}가 categories 개수 {n}보다 많습니다", example=EXAMPLE)
    actual = actual + [None] * (n - len(actual))
    return cats, plan, actual


def _base_index(args, cats, actual):
    b = args.get("base", args.get("base_month"))
    filled = [i for i, v in enumerate(actual) if v is not None]
    need(filled, "actual(실적)이 한 달도 없습니다 — 실적이 있는 달까지 값을 넣고 나머지는 null", example=EXAMPLE)
    if b is None or b == "":
        return filled[-1]
    if isinstance(b, (int, float)) and not isinstance(b, bool):
        i = int(b) - 1
    elif str(b) in cats:
        i = cats.index(str(b))
    else:
        raise ChartInputError(f"base(기준월) {b!r}를 categories에서 찾지 못했습니다", hint="categories의 이름(예: '10월')이나 1부터 센 순번을 넣으세요")
    need(0 <= i < len(cats), f"base(기준월) {b!r}가 범위를 벗어났습니다")
    need(actual[i] is not None, f"기준월 {cats[i]}의 실적이 비어 있습니다")
    return i


def _segments(ax, avoid):
    pts_all = []
    for xs, ys in avoid:
        pts = ax.transData.transform(np.column_stack([xs, ys]))
        for a, b in zip(pts[:-1], pts[1:]):
            if np.any(np.isnan(a)) or np.any(np.isnan(b)):
                continue
            for t in np.linspace(0, 1, 40):
                pts_all.append(a + (b - a) * t)
    return np.array(pts_all) if pts_all else np.zeros((0, 2))


def _fit_label(ax, fig, x, y, lines, *, up=True, avoid=(), start=3.0, step=4.0, tries=8, side=True, far=False):
    """(x, y) 위(up) 또는 아래에 여러 줄 글을 쌓고, 선(avoid: [(xs, ys)])·그림 밖과 겹치면 다른 자리로 옮긴다.
    lines: [(글, 색, 굵게, 크기)] — 위에서 아래 순서. side: 가운데가 막히면(그림 끝을 넘으면) 점 오른쪽·왼쪽으로 붙인 자리도 본다.
    far: 그래도 막히면 점 옆(같은 높이)·더 먼 아래까지 본다."""
    r = fig.canvas.get_renderer()
    segs = _segments(ax, avoid)
    fb = fig.bbox
    cands = []  # (dx, 거리, ha, va 덮어쓰기)
    for k in range(tries):
        off = start + step * k
        cands.append((0.0, off, "center", None))
        if side and k < 2:
            cands += [(5.0, off, "left", None), (-5.0, off, "right", None)]
    if far:  # 점 오른쪽·왼쪽(같은 높이), 그래도 막히면 아래로 더 멀리
        cands += [(8.0, 0.0, "left", "center"), (-8.0, 0.0, "right", "center")]
        cands += [(0.0, start + step * (tries + k), "center", None) for k in range(10)]
    made, best = [], None
    for dx, off, ha, va in cands:
        for t in made:
            t.remove()
        made = []
        cur = off
        for txt, col, bold, size in (list(reversed(lines)) if up else list(lines)):
            t = ax.annotate(txt, (x, y), xytext=(dx, cur if up else -cur), textcoords="offset points", ha=ha,
                            va=va or ("bottom" if up else "top"), fontsize=size, color=col, fontweight="bold" if bold else "normal",
                            annotation_clip=False, zorder=6)
            made.append(t)
            cur += t.get_window_extent(r).height * 72 / fig.dpi + 1.2  # 줄 사이 — 글자 상자가 닿으면 겹침 정리가 글자를 줄인다
        ok = True
        for t in made:
            bb = t.get_window_extent(r)
            if bb.x0 < fb.x0 + 2 or bb.x1 > fb.x1 - 2:
                ok = False
                break
            e = bb.expanded(1.04, 1.15)
            if len(segs) and np.any((segs[:, 0] >= e.x0) & (segs[:, 0] <= e.x1) & (segs[:, 1] >= e.y0) & (segs[:, 1] <= e.y1)):
                ok = False
                break
        if ok:
            return made
        if best is None:
            best = (dx, off, ha, va)
    if best is not None and best != cands[-1]:  # 다 막히면 첫 자리(가장 가까운 자리)로
        for t in made:
            t.remove()
        return _fit_label(ax, fig, x, y, lines, up=up, avoid=(), start=best[1], step=step, tries=1, side=False)
    return made


def draw_plan_actual(args: dict, o: dict) -> Result:
    title, sub, unit = args.get("title"), args.get("subtitle"), args.get("unit")
    cats, plan, actual = _inputs(args)
    n = len(cats)
    b = _base_index(args, cats, actual)
    notes = []
    late = [cats[i] for i in range(b + 1, n) if actual[i] is not None]
    if late:
        notes.append(f"기준월({cats[b]}) 뒤 실적({', '.join(late)})은 그리지 않았습니다")
    act = [actual[i] if i <= b else None for i in range(n)]
    # 1.8.1: 기준월 안에 실적이 빈 달이 있으면 누계 실적에는 0으로 들어가고 누계 계획은 그대로라 달성률이 낮게 나온다 — 말없이 그리지 않고 알린다
    hole = [cats[i] for i in range(b + 1) if act[i] is None]
    if hole:
        notes.append(f"★ 기준월({cats[b]})까지 실적이 빈 달이 있습니다: {', '.join(hole)} — 누계 실적에 0으로 들어가 누계 달성률이 실제보다 낮을 수 있습니다. 실적이 0이면 0을, 아직 모르면 값을 확인해 넣으세요")
    rate = [(act[i] / plan[i] * 100 if (act[i] is not None and plan[i]) else None) for i in range(n)]
    cp = list(np.cumsum(plan))
    ca, s = [], 0.0
    for i in range(n):
        if i <= b:
            s += act[i] or 0
            ca.append(s)
        else:
            ca.append(None)
    annual = as_number(args.get("annual_plan"), "annual_plan") if args.get("annual_plan") is not None else cp[-1]
    cum_rate = ca[b] / cp[b] * 100 if cp[b] else None
    annual_rate = ca[b] / annual * 100 if annual else None
    met = [cats[i] for i in range(b + 1) if rate[i] is not None and rate[i] >= 100]
    dec = decimals_of([v for v in plan + act if v is not None])
    cdec = decimals_of([v for v in cp + ca if v is not None])
    view = str(o.get("view") or "both").lower()
    need(view in ("both", "monthly", "cumulative"), "options.view는 both·monthly·cumulative 중 하나입니다")
    show_m, show_c = view in ("both", "monthly"), view in ("both", "cumulative")
    is_last = b == n - 1
    if n > 12:
        notes.append(f"달이 {n}개라 막대 위 숫자가 겹칠 수 있습니다 — 한 해(12개월)씩 나눠 그리기를 권합니다")
    if show_c and is_last:
        notes.append("기준월이 마지막 달이라 '연간 계획 대비'는 누계 달성률과 같아 따로 적지 않았습니다")

    h_default = 5.6 if (show_m and show_c) else 3.3
    x = np.arange(n)
    with figure(h_default, o) as fig:
        top = top_for(fig, title, sub, o, True)
        if show_m and show_c:  # 칸 제목('월별'·'누계') 자리 — 범례와 겹치지 않게
            top -= 0.14 / fig.get_size_inches()[1]
        bottom = 0.07
        gap = 0.1
        if show_m and show_c:
            hm = (top - bottom - gap) * 0.56
            hc = (top - bottom - gap) - hm
            axm = fig.add_axes([0.1, top - hm, 0.87, hm])
            axc = fig.add_axes([0.1, bottom, 0.87, hc])
        else:
            ax_ = fig.add_axes([0.1, bottom + 0.04, 0.87, top - bottom - 0.04])
            axm, axc = (ax_, None) if show_m else (None, ax_)
        leg = []
        if axm is not None:
            style_axes(axm, grid="y")
            cols = [st.ORANGE if (r_ is not None and r_ >= 100) else st.NAVY for r_ in rate]
            axm.bar(x, plan, width=0.72, color=PLAN_BAR, zorder=2)
            axm.bar([i for i in range(n) if act[i] is not None], [act[i] for i in range(n) if act[i] is not None], width=0.36,
                    color=[cols[i] for i in range(n) if act[i] is not None], zorder=3)
            vmax = max(max(plan), max(v for v in act if v is not None))
            ax_h = axm.get_position().height * fig.get_size_inches()[1] * 72
            headroom = min(0.5, 30 / max(ax_h, 1))
            axm.set_ylim(0, vmax / (1 - headroom))
            axm.set_xlim(-0.6, n - 0.4)
            axm.set_xticks(x, cats)
            axm.yaxis.set_major_formatter(num_formatter())
            axis_unit(axm, unit)
            if show_c:
                axm.set_title("월별", loc="left", fontsize=st.FONT_SIZE - 0.5, color=st.INK2, pad=4)
            fig.canvas.draw()
            for i in range(n):
                if act[i] is None:
                    continue
                _fit_label(axm, fig, i, max(plan[i], act[i]), [(st.fmt(act[i], dec), st.INK, True, st.LABEL_SIZE),
                                                              (f"{rate[i]:.1f}%" if rate[i] is not None else "", st.MUTED, False, st.LABEL_SIZE - 0.6)],
                           start=2.5, tries=1)
            leg += [("월 계획", PLAN_BAR, "patch"), ("월 실적(달성률 100% 이상)", st.ORANGE, "patch"), ("월 실적(100% 미만)", st.NAVY, "patch")]
        if axc is not None:
            style_axes(axc, grid="y")
            axc.plot(x, cp, color=PLAN_LINE, lw=1.6, ls=(0, (1.2, 1.6)), dash_capstyle="round", zorder=4.5)  # 실적 선 위 — 두 선이 붙어도 점선이 보이게
            if not is_last:
                axc.plot([n - 1], [cp[-1]], "o", color=PLAN_LINE, ms=5, mec="white", mew=1.2, zorder=4)
            xs_a = list(range(b + 1))
            axc.plot(xs_a, ca[:b + 1], color=st.NAVY, lw=2, marker="o", ms=3.6, zorder=4)
            axc.plot([b], [ca[b]], "o", color=st.NAVY, ms=6.5, mec="white", mew=1.5, zorder=5)
            cmax = max(cp[-1], max(v for v in ca if v is not None))
            ax_h = axc.get_position().height * fig.get_size_inches()[1] * 72
            headroom = min(0.5, 34 / max(ax_h, 1))
            axc.set_ylim(0, cmax / (1 - headroom))
            axc.set_xlim(-0.6, n - 0.4)
            axc.set_xticks(x, cats)
            axc.yaxis.set_major_formatter(num_formatter())
            axis_unit(axc, unit)
            if show_m:
                axc.set_title("누계", loc="left", fontsize=st.FONT_SIZE - 0.5, color=st.INK2, pad=4)
            fig.canvas.draw()
            lines_ = [(list(range(n)), cp), (xs_a, ca[:b + 1])]
            _fit_label(axc, fig, b, max(ca[b], cp[b]), [(st.fmt(ca[b], cdec), st.NAVY, True, st.LABEL_SIZE),
                                                        (f"{cum_rate:.1f}%" if cum_rate is not None else "", st.NAVY, False, st.LABEL_SIZE - 0.6)],
                       avoid=lines_, start=4)
            if not is_last and annual_rate is not None:
                _fit_label(axc, fig, b, ca[b], [(f"연간 계획 대비 {annual_rate:.1f}%", st.MUTED, False, st.LABEL_SIZE - 0.6)],
                           up=False, avoid=lines_, start=7, step=5, tries=5, far=True)
                _fit_label(axc, fig, n - 1, cp[-1], [(st.fmt(cp[-1], cdec), st.MUTED, True, st.LABEL_SIZE)], avoid=[(xs_a, ca[:b + 1])], start=5)
            leg += [("누계 계획", PLAN_LINE, "dotted"), ("누계 실적", st.NAVY, "line")]
        legend_top(fig, leg, title, sub, o)
        put_title(fig, title, sub, o)
        png = to_png(fig)
    head = ["월", "계획", "실적", "달성률(%)", "누계 계획", "누계 실적", "누계 달성률(%)"]
    rows = [[cats[i], plan[i], act[i], (round(rate[i], 1) if rate[i] is not None else None), cp[i], ca[i],
             (round(ca[i] / cp[i] * 100, 1) if (ca[i] is not None and cp[i]) else None)] for i in range(n)]
    computed = {"base_month": cats[b], "base_index": b + 1, "months_met": met, "months_met_count": len(met), "months_with_actual": sum(v is not None for v in act[:b + 1]),
                "monthly_rate": {cats[i]: round(rate[i], 1) for i in range(b + 1) if rate[i] is not None},
                "cum_plan": cp[b], "cum_actual": ca[b], "cum_rate": round(cum_rate, 1) if cum_rate is not None else None,
                "annual_plan": annual, "annual_rate": round(annual_rate, 1) if annual_rate is not None else None}
    res = Result(png, notes=notes, computed=computed, table=(head, rows))
    res.plan_meta = {"base": b, "annual": annual, "dec": dec, "cdec": cdec, "view": view}
    return res
