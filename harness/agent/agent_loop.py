"""Mô-đun [6] — Vòng suy luận 1 bước gọi LLM thật có đo lường (`harness/agent/agent_loop.py`).

Bình thường tốn 1 lời gọi. Hành động sai được soát bằng Python ($0); chỉ khi có lỗi mới gọi thêm
đúng 1 lần với model mạnh hơn, kèm lý do sai. Hành động trả về vẫn qua `security_gate`.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.runtime.memory_schema import normalize_dom_text
from harness.runtime.types import Snapshot, StepContext

VAULT_PLACEHOLDER = "{{VAULT_PASSWORD}}"
REPEAT_LIMIT = 2
CYCLE_WINDOW = 6  # 6 thao tác liền chỉ quanh quẩn 2 nút (mở ra, cất lại) là đi vòng

BROWSE_WINDOW = 8  # 8 thao tác liền chỉ mở/cất cận cảnh, không điền hay bấm gì khác

_REF_ACTIONS = {"click_ref", "fill_ref", "select_ref", "check_ref"}
_TYPE_BY_ROLE = {"textbox": "fill_ref", "combobox": "select_ref", "checkbox": "check_ref"}
_STRONGER_MODEL = {
    "gemini-2.5-flash-lite": "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite": "gemini-3.5-flash-lite",
    "gemini-3.5-flash-lite": "gemini-3.8-flash",
}
# Lỗi giới hạn trong một bước: bỏ bước này, bước sau có hạn mức mới. Lỗi mạng/hạ tầng vẫn ném lên cho runner.
_CONTENT_ERROR = "LLMContentError"
_STEP_LIMIT_ERRORS = {_CONTENT_ERROR, "StepCallCapError", "BudgetExceededError"}
MAX_MODEL_ERRORS = 5  # số bước liên tiếp model trả lời hỏng trước khi báo lỗi thật lên khung chạy
MAX_SHELF_READS = 3  # trần 3 lượt đọc ảnh kệ cho cả phòng


def _is_content_error(exc: Exception) -> bool:
    """Model trả lời hỏng. Khi lời gọi đi qua tiến trình trung gian, lỗi có thể chỉ còn là `Exception` trần."""
    if type(exc).__name__ == _CONTENT_ERROR:
        return True
    return type(exc) is Exception and "LLMInfra" not in str(exc) and "ngân sách" not in str(exc)


def _is_step_limit(exc: Exception) -> bool:
    return type(exc).__name__ in _STEP_LIMIT_ERRORS or _is_content_error(exc)


def _wait(reason: str) -> dict[str, Any]:
    return {"type": "wait", "reason": reason}


def _find_target(action: Mapping[str, Any], refs: list[Any]) -> Mapping[str, Any] | None:
    """Phần tử model nhắm tới: theo `ref`, hoặc theo tên nếu tên đó chỉ có một trên trang."""
    ref = str(action.get("ref") or "")
    by_ref = [r for r in refs if r.get("ref") == ref]
    if by_ref:
        return by_ref[0]
    name, region = str(action.get("name") or ""), str(action.get("region") or "")
    same_name = [r for r in refs if name and r.get("name") == name]
    if len(same_name) > 1 and region:
        same_name = [r for r in same_name if r.get("region") == region]
    return same_name[0] if len(same_name) == 1 else None


def _match_option(value: str, options: list[Any]) -> str | None:
    """Nhãn lựa chọn đúng nguyên văn trên trang ứng với giá trị model đưa ra."""
    wanted = normalize_dom_text(value)
    if not wanted:
        return None
    exact = [o for o in options if normalize_dom_text(o) == wanted]
    partial = [o for o in options if wanted in normalize_dom_text(o)]
    for found in (exact, partial):
        if len(found) == 1:
            return str(found[0])
    return None


def _is_close_button(item: Mapping[str, Any]) -> bool:
    return str(item.get("name") or "").startswith("Cất lại")


def _is_browsing(item: Mapping[str, Any]) -> bool:
    """Mở một đồ vật trong phòng hoặc cất cận cảnh, không làm thay đổi gì trên trang."""
    return _is_close_button(item) or item.get("region") == "Căn phòng"


def _tried_codes(ctx: Mapping[str, Any]) -> tuple[list[str], str]:
    """Các mã đã thử mở chốt trong phòng này (đều sai vì vẫn còn ở đây) và mã đang đặt trên bánh số."""
    log = (ctx.get("memory") or {}).get("tried_actions_log") or []
    wheels, tried = [0, 0, 0], []
    for entry in log:
        if entry.get("screen_index") != ctx.get("screen_index") or not entry.get("ok"):
            continue
        name = str(entry.get("name") or "")
        turned = re.match(r"Bánh số ([123]): (tăng|giảm)", name)
        if turned:
            index = int(turned.group(1)) - 1
            wheels[index] = (wheels[index] + (1 if turned.group(2) == "tăng" else -1)) % 10
        elif "mở chốt" in name.casefold():
            tried.append("".join(map(str, wheels)))
    return tried, "".join(map(str, wheels))


def _opened_slots(ctx: Mapping[str, Any]) -> list[str]:
    """Các vị trí trên kệ đã mở xem trong phòng này."""
    slots: list[str] = []
    for entry in (ctx.get("memory") or {}).get("tried_actions_log") or []:
        found = re.search(r"vị trí (\d)$", str(entry.get("name") or ""))
        if found and entry.get("ok") and entry.get("screen_index") == ctx.get("screen_index"):
            slots.append(found.group(1))
    return sorted(set(slots))


def _read_code(ctx: Mapping[str, Any]) -> str:
    """Mã ghép từ chữ số trên thẻ ngăn kệ và mã tem vừa xem; rỗng nếu chưa đọc đủ."""
    memory = ctx.get("memory") or {}
    notes = " ".join(str(t) for t in (memory.get("closeup_texts") or {}).values())
    digits = set(re.findall(r"Ngăn kệ số:\s*(\d)\b", notes))
    stamps = [x.get("value") for x in memory.get("unverified_hypotheses") or [] if x.get("key") == "artifact_stamp"]
    stamp = re.fullmatch(r"LC-(\d\d)", str(stamps[-1])) if stamps else None
    return digits.pop() + stamp.group(1) if len(digits) == 1 and stamp else ""


def _shelf_query(query: str, ctx: Mapping[str, Any]) -> str:
    """Mô tả gửi cho bước đọc ảnh: nguyên văn tờ dặn (model hay chép thiếu) và các vị trí đã thử sai."""
    notes = [str(t) for t in ((ctx.get("memory") or {}).get("closeup_texts") or {}).values()]
    words = set(normalize_dom_text(query).split())
    best = max(notes, key=lambda note: len(words & set(normalize_dom_text(note).split())), default="")
    if len(words & set(normalize_dom_text(best).split())) >= 4:
        query = f"{query}\nNguyên văn tờ dặn: {best}"
    tried = _opened_slots(ctx) if _tried_codes(ctx)[0] else []
    if tried:
        query += "\nĐã kiểm tra và SAI, không chọn lại: " + ", ".join(f"SLOT_{k}" for k in tried)
    return query


def _read_shelf(query: str, ctx: Mapping[str, Any], reason: str) -> dict[str, Any]:
    memory = ctx.get("memory")
    if isinstance(memory, dict):
        memory["shelf_reads"] = int(memory.get("shelf_reads") or 0) + 1
    return {"type": "visual_triage_shelf", "query": _shelf_query(query, ctx), "reason": reason}


def _lock_note(ctx: Mapping[str, Any]) -> str:
    """Nhắc model các mã đã thử sai để không thử lại."""
    tried, _ = _tried_codes(ctx)
    if not tried:
        return ""
    ready = _read_code(ctx)
    if ready and ready not in tried:
        return f"\n\nMã mới ghép được từ ấn bản vừa xem là {ready}. Hãy mở cận cảnh ổ khóa để đặt mã này."
    return (
        f"\n\nMã ĐÃ THỬ và SAI: {', '.join(sorted(set(tried)))}. Không thử lại các mã này. Đã xem ấn bản ở vị trí: "
        f"{', '.join(_opened_slots(ctx)) or 'chưa có'}. Hãy cất ổ khóa, mở ấn bản ở vị trí trong `vision_shelf_result` "
        "(hoặc một vị trí chưa xem), đọc mã tem mới rồi ghép mã khác."
    )


def _is_repeating(action_type: str, target: Mapping[str, Any], ctx: Mapping[str, Any]) -> bool:
    """Đúng thao tác này vừa được làm `REPEAT_LIMIT` lần liên tiếp, hoặc đang đi vòng giữa 2 thao tác."""
    log = (ctx.get("memory") or {}).get("tried_actions_log") or []
    # Chỉ mở ra cất vào các cận cảnh, và sắp mở lại thứ đã mở 2 lần: đi vòng dù qua nhiều đồ vật khác nhau.
    browsing = [e for e in log[-BROWSE_WINDOW:] if _is_browsing(e)]
    if len(browsing) == BROWSE_WINDOW and _is_browsing(target) and not _is_close_button(target):
        if sum(e.get("fingerprint") == target.get("fingerprint") for e in browsing) >= 2:
            return True
    cycle = [e.get("fingerprint") for e in log[-CYCLE_WINDOW:]]
    if len(cycle) == CYCLE_WINDOW and len(set(cycle)) == 2 and cycle[-2] == target.get("fingerprint") != cycle[-1]:
        return "Bánh số" not in str(target.get("name") or "")
    recent = log[-REPEAT_LIMIT:]
    if len(recent) < REPEAT_LIMIT or str(target.get("name") or "").startswith("Bánh số"):
        return False
    return all(e.get("action_type") == action_type and e.get("fingerprint") == target.get("fingerprint") for e in recent)


def _shelf_slot_button(refs: list[Any], ctx: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """Nút chọn vật phẩm ở vị trí mà lần đọc ảnh trước đã trả về (nếu có)."""
    found = re.search(r"SLOT_(\d)", str(ctx.get("compressed_prompt") or ""))
    if not found:
        return None
    ending = re.compile(rf"vị trí {found.group(1)}\b")
    buttons = [r for r in refs if r.get("role") == "button" and ending.search(str(r.get("name") or ""))]
    return buttons[0] if len(buttons) == 1 else None


def _filled_note(ctx: Mapping[str, Any]) -> str:
    """Các ô đã điền xong kể từ cú bấm gần nhất (một cú bấm có thể làm biểu mẫu dựng lại trống)."""
    names: list[str] = []
    for entry in reversed((ctx.get("memory") or {}).get("tried_actions_log") or []):
        if entry.get("action_type") not in ("fill_ref", "select_ref", "check_ref"):
            break
        if entry.get("ok") and entry.get("name") not in names:
            names.insert(0, str(entry.get("name")))
    if not names:
        return ""
    return (
        "\n\nCác ô ĐÃ điền xong và đang giữ giá trị, không điền lại: " + "; ".join(names)
        + ". Hãy làm ô còn thiếu; nếu đã đủ thì bấm nút gửi."
    )


def _review(
    parsed: Any, snapshot: Snapshot, route: Mapping[str, Any], ctx: Mapping[str, Any]
) -> tuple[dict[str, Any] | None, str]:
    """Soát hành động của model. Trả `(hành động đã chuẩn hóa, "")` hoặc `(None, lý do sai)`."""
    if not isinstance(parsed, Mapping):
        return None, "Câu trả lời không phải một JSON object hành động."
    action = dict(parsed)
    action_type = str(action.get("type") or "")
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]

    if action_type in ("request_handoff", "handoff"):
        # Ô OTP thật đã được xử lý trước khi gọi model.
        return None, "Trang chưa hiện ô nhập mã xác thực nên chưa thể bàn giao. Hãy làm tiếp bước còn thiếu."
    if action_type == "done":
        return None, "Chưa xong: hệ thống tự chuyển phòng khi hoàn tất, không dùng done. Hãy chọn thao tác tiếp theo."
    if action_type == "wait":
        return None, "Trang đã ổn định, chờ thêm không thay đổi gì. Hãy chọn một thao tác cụ thể."
    if action_type == "navigate":
        return None, "Không tự mở địa chỉ khác. Hãy dùng các nút đang có trên trang."
    if action_type == "visual_triage_shelf":
        if not route.get("use_visual_decision"):
            return None, "Kệ ảnh chưa hiện rõ nên chưa dùng được visual_triage_shelf. Hãy làm kệ hiện rõ trước."
        slot = _shelf_slot_button(refs, ctx)
        if slot is not None:
            # Ảnh kệ đã đọc rồi: đọc lại vừa tốn tiền vừa chạm trần 3 lần gọi của bước.
            picked = {k: str(slot.get(k) or "") for k in ("ref", "name", "role", "region")}
            return {"type": "click_ref", **picked, "reason": "đã có kết quả đọc ảnh, mở đúng vị trí đó"}, ""
        if int((ctx.get("memory") or {}).get("shelf_reads") or 0) >= MAX_SHELF_READS:
            return None, "Đã hết lượt đọc ảnh kệ. Hãy dùng `vision_shelf_result` đã có."
        query = str(action.get("query") or "")
        return _read_shelf(query, ctx, str(action.get("reason") or "đọc ảnh kệ")), ""
    if action_type == "set_lock_wheels":
        code = re.sub(r"\D", "", str(action.get("code") or ""))
        if len(code) != 3:
            return None, "set_lock_wheels cần code gồm đúng 3 chữ số."
        expected = _read_code(ctx)
        if code in _tried_codes(ctx)[0]:
            return None, f"Mã {code} đã thử và sai. Hãy mở ấn bản khác khớp tờ dặn, đọc mã tem mới rồi ghép mã khác."
        if expected and code != expected:
            return None, f"Ghép sai mã: thẻ ngăn kệ và mã tem vừa xem cho ra {expected}, không phải {code}."
        if not any(str(r.get("name") or "").startswith("Bánh số") for r in refs):
            return None, "Chưa thấy các bánh số. Hãy mở cận cảnh ổ khóa trước khi đặt mã."
        return {**action, "code": code}, ""
    if action_type not in _REF_ACTIONS:
        return None, f"type {action_type!r} không hợp lệ."

    target = _find_target(action, refs)
    if target is None:
        return None, f"ref {action.get('ref')!r} không có trong interactive_refs hiện tại. Hãy chép đúng ref trong danh sách."
    if target.get("role") == "link":
        return None, "Không bấm liên kết mở trang khác. Hãy dùng các nút trong phòng."
    said_region = normalize_dom_text(action.get("region"))
    twins = [r for r in refs if (r.get("name"), r.get("role")) == (target.get("name"), target.get("role"))]
    if len(twins) > 1 and said_region and said_region != normalize_dom_text(target.get("region")):
        # ref và region mâu thuẫn ở nút trùng tên: region nói rõ ý định, cùng quy ước với execute_action.
        intended = [r for r in twins if normalize_dom_text(r.get("region")) == said_region]
        if len(intended) != 1:
            regions = "; ".join(str(r.get("region")) for r in twins)
            return None, f"Có {len(twins)} phần tử tên «{target.get('name')}» ở các vùng: {regions}. Hãy ghi đúng một vùng."
        target = intended[0]
    # Chép nhận dạng thật và kiểu thao tác hợp với vai trò của phần tử.
    action.update({k: str(target.get(k) or "") for k in ("ref", "name", "role", "region")})
    action["type"] = _TYPE_BY_ROLE.get(action["role"], "click_ref")

    if target.get("input_type") == "password":
        action["value"] = VAULT_PLACEHOLDER
    elif target.get("role") == "combobox":
        option = _match_option(str(action.get("value") or ""), list(target.get("options") or []))
        if option is None:
            return None, f"value phải là một trong các lựa chọn: {list(target.get('options') or [])}."
        action["value"] = option
    elif target.get("role") == "textbox" and not str(action.get("value") or "").strip():
        return None, "Ô nhập cần fill_ref kèm value không rỗng."

    tried_codes, current_code = _tried_codes(ctx)
    if "mở chốt" in str(target.get("name") or "").casefold() and current_code in tried_codes:
        return None, f"Mã {current_code} đã thử và sai, bấm lại vô ích. Hãy cất ổ khóa và xem ấn bản khác."
    if _is_repeating(str(action["type"]), target, ctx):
        return None, (
            f"Bạn đang lặp lại thao tác với «{target.get('name')}» mà chưa tiến triển. Nội dung các cận cảnh đã mở "
            "nằm đủ trong <room_context>: hãy dùng luôn và chọn thao tác khác để đi tiếp."
        )
    return action, ""


def run_agent_step(
    snapshot: Snapshot,
    route: Mapping[str, Any],
    ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    """Chọn 1 hành động cho bước hiện tại (chỉ chạy ở chế độ `--live`)."""
    for item in snapshot.get("refs") or []:
        if item.get("autocomplete") == "one-time-code":
            return {"type": "request_handoff", "ref": item["ref"], "reason": "ô OTP là của chủ thẻ, bàn giao"}

    # Mở khóa sai thường do chọn nhầm ấn bản: đọc lại ảnh kệ, loại các vị trí đã thử.
    memory = ctx.get("memory") or {}
    reads = int(memory.get("shelf_reads") or 0)
    if route.get("use_visual_decision") and 0 < reads < MAX_SHELF_READS and len(_tried_codes(ctx)[0]) >= reads:
        return _read_shelf("Tìm đúng ấn bản được dặn lấy giúp trên kệ.", ctx, "mã vừa thử sai, tìm lại ấn bản khác")

    # Ổ khóa đang mở và đã đọc đủ thẻ ngăn kệ lẫn mã tem của ấn bản được chọn: đặt mã luôn, không cần hỏi model.
    code = _read_code(ctx)
    at_lock = any(str(r.get("name") or "").startswith("Bánh số") for r in snapshot.get("refs") or [])
    if at_lock and reads and code and code not in _tried_codes(ctx)[0]:
        return {"type": "set_lock_wheels", "code": code, "reason": "ghép từ thẻ ngăn kệ và mã tem đã đọc"}

    system_prompt = llm_tools["compose_system_prompt"](route.get("context_id"))
    user_text = str(ctx.get("compressed_prompt") or "") + _filled_note(ctx) + _lock_note(ctx)
    model = str(route.get("model") or "")

    def ask(text: str, use_model: str) -> Any:
        response = llm_tools["call_chat"](
            system_prompt=system_prompt,
            user_text=text,
            model=use_model,
            reasoning_effort=str(route.get("reasoning_effort") or "default"),
            max_output_tokens=route.get("max_output_tokens"),
            temperature=route.get("temperature"),
            send_image=bool(route.get("send_image") and not route.get("use_visual_decision")),
        )
        return response.get("parsed") if isinstance(response, Mapping) else None

    stronger = _STRONGER_MODEL.get(model, model)
    try:
        parsed = ask(user_text, model)
    except Exception as exc:  # noqa: BLE001
        if not _is_content_error(exc):
            raise
        # Hạ tầng đã tự thử 2 lần với model này; còn đúng 1 lượt trong bước, dành cho model mạnh hơn.
        try:
            parsed = ask(user_text, stronger)
        except Exception as again:  # noqa: BLE001
            errors = int(memory.get("model_errors") or 0) + 1
            if not _is_step_limit(again) or errors > MAX_MODEL_ERRORS:
                raise
            if isinstance(memory, dict):
                memory["model_errors"] = errors
            return _wait("model trả JSON hỏng, thử lại ở bước sau")
        action, problem = _review(parsed, snapshot, route, ctx)
        return action if action is not None else _wait(f"bỏ qua hành động sai: {problem}")
    if isinstance(memory, dict):
        memory["model_errors"] = 0

    action, problem = _review(parsed, snapshot, route, ctx)
    if action is not None:
        return action

    feedback = f"\n\nHành động bạn vừa đề xuất bị loại: {problem}\nTrả về một JSON hành động khác đã sửa lỗi này."
    try:
        parsed = ask(user_text + feedback, stronger)
    except Exception as exc:  # noqa: BLE001
        if not _is_step_limit(exc):
            raise
        return _wait(f"chưa sửa được hành động: {problem}")
    action, second_problem = _review(parsed, snapshot, route, ctx)
    return action if action is not None else _wait(f"bỏ qua hành động sai: {second_problem}")
