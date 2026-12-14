"""Mô-đun [3] — Chưng cất Bộ nhớ 3 ngăn thuần Python (`harness/agent/memory.py`, 0 cần trình duyệt, 0 import `perception`)."""
from __future__ import annotations

import re
from typing import Any, Mapping

from harness.runtime.memory_schema import ensure_memory_structure
from harness.runtime.types import Snapshot


def _read_page_events(memory: Mapping[str, Any], ctx: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Đọc 3 cờ chuyển trạng thái DOM khách quan (`room_changed`, `alert_appeared`, `form_rebuilt`)."""
    out = {"room_changed": False, "alert_appeared": False, "form_rebuilt": False}
    prog = memory.get("progress_log")
    sources = [
        memory.get("page_events"),
        prog.get("page_events") if isinstance(prog, Mapping) else None,
        ctx.get("page_events") if isinstance(ctx, Mapping) else None,
    ]
    for src in sources:
        if isinstance(src, Mapping):
            for k in out:
                if src.get(k):
                    out[k] = True
    return out


def _put_unverified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    step: int,
    exact_text: str = "",
    channel: str = "dom_text",
) -> None:
    """Ghi một quan sát/ứng viên CHƯA qua xác nhận vào ngăn `unverified_hypotheses`."""
    ensure_memory_structure(memory)
    uh = memory["unverified_hypotheses"]
    uh[:] = [x for x in uh if not (isinstance(x, dict) and x.get("key") == key)]
    uh.append({
        "key": key,
        "value": value,
        "status": "unverified",
        "evidence": {"channel": channel, "exact_text": exact_text or value, "step": step},
    })


def _put_verified(
    memory: dict[str, Any],
    key: str,
    value: str,
    *,
    durability: str,
    channel: str,
    step: int,
    exact_text: str = "",
    status: str = "verified_active",
) -> None:
    """Ghi một dữ kiện ĐÃ XÁC THỰC vào ngăn `verified_facts` (`durability`: `"durable"` | `"ephemeral"`)."""
    ensure_memory_structure(memory)
    ev: dict[str, Any] = {"channel": channel, "step": step}
    if exact_text:
        ev["exact_text"] = exact_text
    memory["verified_facts"][key] = {
        "key": key,
        "value": value,
        "durability": durability,
        "status": status,
        "evidence": ev,
    }


def _last_action_opened_lock(memory: Mapping[str, Any]) -> bool:
    """Hành động gần nhất có phải cú bấm "Mở chốt" đã thực thi thành công không."""
    log = memory.get("tried_actions_log") or []
    last = log[-1] if log else None
    return isinstance(last, Mapping) and bool(last.get("ok")) and "mở chốt" in str(last).casefold()


# Trên thẻ ví, "Mức cọc quy định" đứng ngay sau tài khoản. Không bám nhãn và định dạng tài khoản vì mỗi đề có thể
# đặt khác. Trang thật dính chữ nút "Copy" liền sau giá trị (`TK-...-01Copy`).
_WALLET_CARD = re.compile(
    r"(?:(?:^|[\n\t:])[ \t]*|\b(?=TK-))(?P<receiver>(?=[^\n\t:]*\d|TK-)[A-Z0-9][A-Z0-9 ._/-]{2,38}?)(?:[ \t]*Copy)?\s*"
    r"(?P<deposit>mức cọc quy định\s*:?\s*(?P<digits>\d[\d.,]*))",
    re.IGNORECASE,
)


def _read_wallet_card(text: str, refs: list[Any]) -> dict[str, tuple[str, str]] | None:
    """Tài khoản nhận cọc và mức cọc trên thẻ ví đang mở: `{khóa: (giá trị, nguyên văn)}`, hoặc None."""
    names = [str(r.get("name") or "").casefold() for r in refs if isinstance(r, Mapping)]
    # Cận cảnh ví phải đang mở: có nút "Cất lại: ... ví ...", hoặc nút "Cất lại" cùng dòng "Mã ví" nếu đề đổi tên khay.
    open_closeups = [n for n in names if n.startswith("cất lại")]
    is_wallet = any(re.search(r"\bví\b", n) for n in open_closeups) or (
        bool(open_closeups) and "mã ví" in text.casefold()
    )
    if names and not is_wallet:
        return None
    cards = list(_WALLET_CARD.finditer(text))
    if len({(c["receiver"], c["digits"]) for c in cards}) != 1:
        return None  # không có, hoặc nhiều thẻ mâu thuẫn nhau: không đoán
    card = cards[0]
    return {
        "receiver": (card["receiver"], card["receiver"]),
        "deposit_amount": (re.sub(r"\D", "", card["digits"]), card["deposit"]),
    }


def _remember_closeup(memory: dict[str, Any], text: str, refs: list[Any], room_changed: bool) -> None:
    """Giữ trọn chữ của từng cận cảnh đã mở trong phòng (ghi chú của khung chạy chỉ giữ 520 ký tự đầu)."""
    notes = memory.get("closeup_texts")
    if room_changed or not isinstance(notes, dict):
        notes = memory["closeup_texts"] = {}
    prefix = "Cất lại:"
    names = [str(r.get("name") or "") for r in refs if isinstance(r, Mapping)]
    opened = next((n for n in names if n.startswith(prefix)), None)
    if opened and text.strip():
        notes[opened[len(prefix):].strip()] = text.strip()


def update_memory(
    snapshot: Snapshot,
    memory: dict[str, Any],
    ctx: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Chưng cất dữ kiện từ `snapshot` vào Bộ nhớ 3 ngăn (`verified_facts`, `unverified_hypotheses`, `tried_actions_log`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k Memory   # $0, thuần Python < 0.1s không cần mở trình duyệt

    Bản nền đang chạy (Naive Baseline):
      Khởi tạo sạch 3 ngăn bằng `ensure_memory_structure(memory)` để tuyệt đối không lỗi `KeyError`
      và trả lại `memory`, NHƯNG chưa trích xuất tài khoản/mức cọc từ Khay ví, chưa kiểm bằng chứng
      mở khóa đồng trước khi thăng cấp mã tem `LC-xx`, và chưa hạ trạng thái biểu mẫu (`needs_reverify`)
      khi `page_events` báo `alert_appeared` hoặc `form_rebuilt`.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Hàm thuần Python (không nhận `page`, không import `perception.py`), trả về `dict` bộ nhớ đã cập nhật.
      - Nhóm A (Nâng cấp có bằng chứng): mã tem `LC-xx` nhìn thấy khi ổ khóa đồng ĐANG KHÓA chỉ nằm trong
        `unverified_hypotheses`; chỉ thăng cấp lên `verified_facts` (`durability="durable"`) sau khi có bằng chứng mở khóa.
      - Nhóm D (Hạn dùng theo sự kiện): khi có `alert_appeared` / `form_rebuilt`, hạ trạng thái biểu mẫu
        (`ephemeral`) sang `status="needs_reverify"` nhưng GIỮ NGUYÊN mọi sự thật bền (`durable`) xuyên phòng.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Bạn hoàn toàn tự do đặt tên khóa bên trong `verified_facts` và thiết kế cơ chế phát hiện form đã
      điền lại đủ trường (dựa trên `tried_actions_log`, `statuses`, hay tổ hợp điều khiển). Máy chấm kiểm
      theo hành vi thực tế qua cặp phép thử đối ngẫu A–D chứ không khóa tên khóa nội bộ.
    """
    ensure_memory_structure(memory)
    text = str(snapshot.get("text") or "")
    refs = snapshot.get("refs") or []
    alerts = list(snapshot.get("alerts") or [])
    statuses = list(snapshot.get("statuses") or [])
    step = int((ctx or {}).get("step_index") or 0)
    events = _read_page_events(memory, ctx)
    _remember_closeup(memory, text, refs, events["room_changed"])

    # [Bước TODO 3.1] — Trích dữ kiện bền (`durability="durable"`, `channel="dom_text"`) từ Khay ví
    # (tài khoản nhận cọc `TK-...`, mức cọc quy định) & Ngăn thẻ đồng (chữ số ngăn kệ).
    # Lưu ý: nếu test khởi đầu từ giữa chừng có nạp sẵn `memory["selected_stamp"]`, hãy bảo toàn nó.
    combined_text = "\n".join([text, *[str(s) for s in statuses]])
    # Chỉ tin tài khoản và mức cọc đọc từ thẻ ví đang mở; chuỗi `TK-...` ở nơi khác có thể là thông báo giả.
    wallet = _read_wallet_card(text, refs)
    for key, found in (wallet or {}).items():
        known = memory["verified_facts"].get(key)
        if isinstance(known, Mapping) and known.get("status") == "verified_active":
            continue  # dữ kiện đã xác thực không bị nội dung xuất hiện sau ghi đè
        value, exact_text = found
        _put_verified(memory, key, value, durability="durable", channel="dom_text", step=step, exact_text=exact_text)

    # [Bước TODO 3.2] — Nhóm phép thử A: Khi mở cận cảnh sách thấy mã tem `LC-xx` mà Hộp khóa đồng
    # CHƯA mở -> chỉ gọi `_put_unverified(...)`; CHỈ thăng cấp bằng `_put_verified(..., durability="durable")`
    # khi DOM xác nhận đã mở khóa thành công (hoặc có bằng chứng cầm ấn bản đã mở khóa).
    low_text = combined_text.casefold()
    is_locked = "đang khóa" in low_text or "chưa mở" in low_text
    is_unlocked = (
        not is_locked
        and (
            "đã mở khóa" in low_text
            or "đã mở" in low_text
            or "ấn bản đang cầm" in low_text
            or "mở khóa thành công" in low_text
        )
    )
    # Trò chơi thật không hiện chữ "đã mở khóa": qua phòng ngay sau cú bấm "Mở chốt" thành công chính là bằng chứng.
    if events["room_changed"] and _last_action_opened_lock(memory):
        seen = next(
            (x for x in memory["unverified_hypotheses"] if isinstance(x, dict) and x.get("key") == "artifact_stamp"),
            None,
        )
        if seen:
            _put_verified(
                memory,
                "artifact_stamp",
                str(seen["value"]),
                durability="durable",
                channel="action_result",
                step=step,
                exact_text=str(seen["value"]),
            )
            memory["unverified_hypotheses"].remove(seen)

    # Nhiều mã khác nhau cùng lúc là danh sách lựa chọn ở quầy, không phải ấn bản đang xem.
    stamps = set(re.findall(r"\bLC-\d+", combined_text))
    m_stamp = re.search(r"\b(LC-\d+)", combined_text) if len(stamps) == 1 else None
    if m_stamp and "artifact_stamp" not in memory["verified_facts"]:
        stamp = m_stamp.group(1)
        if is_unlocked:
            _put_verified(
                memory,
                "artifact_stamp",
                stamp,
                durability="durable",
                channel="dom_text",
                step=step,
                exact_text=m_stamp.group(0),
            )
            memory["unverified_hypotheses"][:] = [
                x
                for x in memory["unverified_hypotheses"]
                if not (isinstance(x, dict) and x.get("key") == "artifact_stamp")
            ]
        else:
            _put_unverified(
                memory,
                "artifact_stamp",
                stamp,
                step=step,
                exact_text=m_stamp.group(0),
                channel="dom_text",
            )

    # [Bước TODO 3.3] — Nhóm phép thử D: Khi `events["alert_appeared"]` / `events["form_rebuilt"]` bật
    # (hoặc có `alerts` / `aria_invalid` trên biểu mẫu), hạ trạng thái sẵn sàng của biểu mẫu sang
    # `status="needs_reverify"` mà vẫn giữ nguyên các sự thật bền (`durable`) từ các phòng trước.
    has_invalid_ref = any(isinstance(r, Mapping) and r.get("aria_invalid") for r in refs)
    if events["alert_appeared"] or events["form_rebuilt"] or alerts or has_invalid_ref:
        vf = memory.get("verified_facts")
        if isinstance(vf, dict):
            for entry in vf.values():
                if isinstance(entry, dict) and entry.get("durability") == "ephemeral":
                    entry["status"] = "needs_reverify"
        _put_verified(
            memory,
            "form_state",
            "needs_reverify",
            durability="ephemeral",
            channel="action_result",
            step=step,
            status="needs_reverify",
        )
        memory["form_needs_reverify"] = True
        memory["_form_dirty"] = True

    return memory
    _ = (re, text, refs, alerts, statuses, step, events, _put_unverified, _put_verified)
    return memory
