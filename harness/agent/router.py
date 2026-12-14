"""Mô-đun [4] — Định tuyến 5 model Gemini, cắt khối `SKILL.md` & bật thị giác kệ ảnh (`harness/agent/router.py`).

Mọi quyết định đọc từ dấu hiệu trên trang (vai trò WAI-ARIA, nhãn đồ vật) và lỗi gần nhất, không đếm thứ tự phòng.
"""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import ModelRoute, Snapshot, StepContext

# Bậc model theo độ khó của bước (đổi model ở đây khi tinh chỉnh chi phí).
MODEL_STANDARD = "gemini-3.1-flash-lite"   # gom manh mối, thao tác nhiều bước
MODEL_CAREFUL = "gemini-3.5-flash-lite"    # đối chiếu quy chế, biểu mẫu thanh toán
MODEL_RESCUE = "gemini-3.8-flash"          # gỡ kẹt

# Tên khối phải trùng tiêu đề `## [CONTEXT: <tên>]` trong SKILL.md.
CTX_LOBBY = "tien_sanh"
CTX_SHELF = "muc_luc"
CTX_CHAMBER = "khi_ap"
CTX_CASHIER = "thu_ngan"

MIN_SHELF_IMAGES = 3
STUCK_WINDOW = 3

# Từ khóa đã bỏ dấu, nên «khoá» và «khóa» được coi như nhau.
_CONTEXT_SIGNS: tuple[tuple[str, str], ...] = (
    (CTX_CASHIER, r"thu ngan|khay vi|so giao dich|dat coc|thanh toan|bien lai"),
    (CTX_CHAMBER, r"khi ap|quy che|ho so|bao goi"),
    (CTX_SHELF, r"hop khoa|o khoa|ngan the|to dan|banh so|gia trung bay|giat day"),
    (CTX_LOBBY, r"kiem the|dang nhap|mat khau"),
)

_PROFILES: dict[str, dict[str, Any]] = {
    CTX_LOBBY: {
        "model": "",  # rỗng = model chat rẻ nhất
        "reasoning_effort": "none",
        "max_output_tokens": 600,
        "subgoal": "điền đúng biểu mẫu vào cửa theo nhãn từng ô",
    },
    CTX_SHELF: {
        "model": MODEL_STANDARD,
        "reasoning_effort": "low",
        "max_output_tokens": 2000,  # 900 làm JSON bị cắt giữa chừng khi model phải suy nghĩ lâu
        "subgoal": "gom đủ manh mối, chọn đúng ấn bản, mở khóa",
    },
    CTX_CHAMBER: {
        "model": MODEL_CAREFUL,
        "reasoning_effort": "low",
        "max_output_tokens": 2000,
        "subgoal": "đọc hồ sơ và quy chế của phiên này rồi vận hành trạm",
    },
    CTX_CASHIER: {
        "model": MODEL_CAREFUL,
        "reasoning_effort": "low",
        "max_output_tokens": 2000,
        "subgoal": "đặt cọc đúng một lần rồi bàn giao OTP cho chủ thẻ",
    },
}
_UNKNOWN_PROFILE: dict[str, Any] = {
    "model": MODEL_CAREFUL,
    "reasoning_effort": "low",
    "max_output_tokens": 2000,
    "subgoal": "nhận diện khu vực từ các nút đang hiển thị",
}

_DIACRITICS = str.maketrans(
    "àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵđ",
    "a" * 17 + "e" * 11 + "i" * 5 + "o" * 17 + "u" * 11 + "y" * 5 + "d",
)


def _plain(text: Any) -> str:
    return str(text or "").lower().translate(_DIACRITICS)


def _detect_context(refs: list[Any], shelf_visible: bool) -> str | None:
    """Khu vực hiện tại theo nhãn nút/ô trên trang; None (nạp trọn SKILL.md) nếu không nhận ra."""
    if any(r.get("autocomplete") == "one-time-code" for r in refs):
        return CTX_CASHIER
    if shelf_visible:
        return CTX_SHELF
    if any(r.get("input_type") == "password" for r in refs):
        return CTX_LOBBY
    # Nhãn cửa mang tên phòng KẾ TIẾP, tính vào sẽ nhận nhầm phòng.
    labels = [_plain(r.get("name")) for r in refs]
    labels = [label for label in labels if not label.startswith("cua ")]
    for context_id, pattern in _CONTEXT_SIGNS:
        if any(re.search(pattern, label) for label in labels):
            return context_id
    return None


def _is_stuck(memory: Mapping[str, Any]) -> bool:
    """Các thao tác gần nhất đều bị chặn/lỗi, hoặc lặp y hệt nhau trong cùng phòng."""
    log = [e for e in (memory.get("tried_actions_log") or []) if isinstance(e, Mapping)]
    recent = log[-STUCK_WINDOW:]
    if len(recent) >= 2 and all(not e.get("ok", True) for e in recent[-2:]):
        return True
    if len(recent) < STUCK_WINDOW:
        return False
    # Xoay bánh số bấm lặp một nút là bình thường.
    if any(_plain(e.get("name")).startswith("banh so") for e in recent):
        return False
    return len({(e.get("room"), e.get("action_type"), e.get("fingerprint")) for e in recent}) == 1


def select_model(snapshot: Snapshot, ctx: StepContext) -> ModelRoute:
    """Chọn model, khối `SKILL.md` và cờ thị giác cho bước hiện tại.

    - Kệ nhiều ảnh: bật `use_visual_decision` (model chat không tự nhìn ảnh).
    - Phòng dễ dùng model rẻ; quy chế và thanh toán dùng model cẩn thận hơn.
    - Lỗi/bị chặn/lặp liên tiếp: tạm nâng lên `MODEL_RESCUE`, gỡ được thì tự hạ lại.
    """
    refs = [r for r in (snapshot.get("refs") or []) if isinstance(r, Mapping)]
    shelf_visible = sum(1 for r in refs if r.get("role") == "img") >= MIN_SHELF_IMAGES
    context_id = _detect_context(refs, shelf_visible)
    profile = _PROFILES.get(context_id or "", _UNKNOWN_PROFILE)

    model = profile["model"] or cheapest_chat_model()
    effort = profile["reasoning_effort"]
    max_output = profile["max_output_tokens"]
    reason = f"khu vực {context_id or 'chưa rõ'}"

    failures = int(ctx.get("consecutive_failures") or 0)
    if failures >= 2 or ctx.get("weak_requested_upgrade") or _is_stuck(ctx.get("memory") or {}):
        model, effort, max_output = MODEL_RESCUE, "low", 2000
        reason += ", đang kẹt nên nâng bậc model"

    return {
        "model": model,
        "reasoning_effort": effort,
        "max_output_tokens": max_output,
        "temperature": 0.1,
        "send_image": False,
        "use_visual_decision": shelf_visible,
        "context_id": context_id,
        "subgoal": profile["subgoal"],
        "reason": reason,
    }
