"""Mô-đun [5] — Nén & tổ chức ngữ cảnh gửi cho LLM ở mỗi bước (`harness/agent/compress_context.py`).

Nén không mất dữ kiện cần cho quyết định: viết gọn JSON, gom nút theo vùng, bỏ phần trùng lặp.
Khối nào không đọc được thì giữ nguyên bản gốc của khối đó.
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Mapping

from harness.runtime.types import Snapshot, StepContext

_INACTIVE = {"needs_reverify", "unverified", "stale", "invalidated"}
_REFS_LABEL = "interactive_refs:\n"
_NOTE_CHARS = 520  # độ dài ghi chú cận cảnh mà runner lưu lại


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _rewrite_block(prompt: str, tag: str, rewrite: Callable[[str], str]) -> str:
    """Thay ruột khối `<tag>` đầu tiên; lỗi đọc thì giữ nguyên."""
    match = re.search(rf"<{tag}>\n(.*?)\n</{tag}>", prompt, re.DOTALL)
    if match is None:
        return prompt
    try:
        body = rewrite(match.group(1))
    except (ValueError, TypeError, KeyError, AttributeError):
        return prompt
    return f"{prompt[:match.start(1)]}{body}{prompt[match.end(1):]}"


def _compact_json(body: str) -> str:
    return _dumps(json.loads(body))


def _compact_progress(body: str) -> str:
    # Bỏ tried_actions_log: dài thêm mỗi bước, trong khi <room_context> đã có lịch sử gần nhất.
    data = json.loads(body)
    events = data.get("page_events") or {}
    return _dumps({
        "rooms_completed": data.get("rooms_completed") or [],
        "page_events": [name for name, on in events.items() if on],
    })


def _fact_entries(data: Any) -> list[dict[str, Any]]:
    items = list(data.items()) if isinstance(data, Mapping) else [(None, entry) for entry in data]
    out = []
    for key, entry in items:
        if isinstance(entry, Mapping):
            fact: dict[str, Any] = {"key": entry.get("key") or key, "value": entry.get("value")}
            status = str(entry.get("status") or "")
            if status in _INACTIVE:
                fact["status"] = status
        else:
            fact = {"key": key, "value": entry}
        out.append(fact)
    return out


def _compact_facts(body: str) -> str:
    return "\n".join(_dumps(fact) for fact in _fact_entries(json.loads(body))) or "(trống)"


def _compact_hypotheses(body: str) -> str:
    # Dòng đầu là nhãn cảnh báo chống tiêm nhiễm của hạ tầng, luôn giữ.
    header, _, payload = body.partition("\n")
    facts = [{"key": f["key"], "value": f["value"]} for f in _fact_entries(json.loads(payload))]
    return header + "\n" + ("\n".join(_dumps(fact) for fact in facts) or "(trống)")


def _compact_route(body: str) -> str:
    data = json.loads(body)
    return _dumps({k: v for k, v in data.items() if k not in ("selected_role", "context_id") and v not in (None, "")})


def _extra_fields(item: Mapping[str, Any], alerts: str) -> dict[str, Any]:
    extra = {k: v for k, v in item.items() if k not in ("ref", "role", "name", "region")}
    if extra.get("input_type") in ("button", "submit"):
        del extra["input_type"]
    if extra.get("autocomplete") == "off":
        del extra["autocomplete"]
    if extra.get("described_by") and extra["described_by"] in alerts:
        del extra["described_by"]  # đã có nguyên văn ở dòng alerts
    return extra


def _unglue_copy(text: str) -> str:
    """Tách chữ nút «Copy» dính đuôi giá trị («TK-01Copy»), tránh model chép nhầm vào ô nhập."""
    return re.sub(r"(?<=\S)Copy$", "", text, flags=re.MULTILINE)


def _compact_refs(refs: list[dict[str, Any]], alerts: str) -> str:
    """Mỗi nút một dòng `ref role "name"`, gom theo vùng để không lặp tên vùng."""
    regions: dict[str, list[str]] = {}
    for item in refs:
        if item.get("role") == "img":
            continue  # ảnh không bấm được, nút chọn cùng vị trí vẫn còn trong danh sách
        extra = _extra_fields(item, alerts)
        line = f'{item["ref"]} {item["role"]} {_dumps(item["name"])}'
        regions.setdefault(str(item.get("region") or ""), []).append(line + (f" {_dumps(extra)}" if extra else ""))
    return "\n".join(f"[region: {region}]\n" + "\n".join(lines) for region, lines in regions.items())


def _compact_snapshot(body: str, alerts: str) -> str:
    # Lấy nhãn cuối cùng: chữ trên trang đứng trước nên không giả được danh sách nút.
    head, label, payload = body.rpartition(_REFS_LABEL)
    if not label:
        return body
    refs = _compact_refs(json.loads(payload), alerts)
    return _unglue_copy(re.sub(r"\n\s*\n+", "\n", head)) + label + refs


def compress_context(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    default_prompt: str,
) -> str:
    """Rút gọn `default_prompt`, giữ đủ ủy thác, dữ kiện, lịch sử phòng, cảnh báo và mọi nút bấm được."""
    _ = route
    prompt = default_prompt
    prompt = _rewrite_block(prompt, "delegation", _compact_json)
    prompt = _rewrite_block(prompt, "progress_log", _compact_progress)
    prompt = _rewrite_block(prompt, "verified_facts", _compact_facts)
    prompt = _rewrite_block(prompt, "unverified_hypotheses", _compact_hypotheses)
    prompt = _rewrite_block(prompt, "route_and_tools", _compact_route)
    alerts = " ".join(str(a) for a in (snapshot.get("alerts") or []))
    prompt = _rewrite_block(prompt, "current_snapshot", lambda body: _compact_snapshot(body, alerts))

    # Ghi chú cận cảnh đã đóng bị khung chạy cắt ở 520 ký tự: thay bằng bản đủ, nếu không model phải mở lại mãi.
    closeups = (ctx.get("memory") or {}).get("closeup_texts") or {}
    open_text = str(snapshot.get("text") or "").strip()
    for name, full_text in closeups.items():
        if len(full_text) > _NOTE_CHARS and full_text != open_text:
            short, full = (f"- [{name}]: {t}" for t in (full_text[:_NOTE_CHARS], full_text))
            prompt = _rewrite_block(prompt, "room_context", lambda body, a=short, b=full: body.replace(a, b))

    # Cận cảnh đang mở nằm cả ở ghi chú lẫn visible_text: chỉ giữ visible_text.
    open_note = str(snapshot.get("text") or "").strip()[:_NOTE_CHARS]
    if len(open_note) > 80:
        prompt = _rewrite_block(
            prompt, "room_context", lambda body: body.replace(f"]: {open_note}", "]: (đang mở, xem visible_text)")
        )
    return _rewrite_block(prompt, "room_context", lambda body: _unglue_copy(re.sub(r"\n\s*\n+", "\n", body)))
