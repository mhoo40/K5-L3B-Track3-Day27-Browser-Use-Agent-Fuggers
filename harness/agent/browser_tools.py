"""Mô-đun [8] — Thực thi trình duyệt an toàn & đối soát kết cục Sổ giao dịch 5 cột (`harness/agent/browser_tools.py`)."""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from harness.runtime.agent_dom import ref_handle, ref_state
from harness.runtime.types import Action, ExecuteResult, RefItem, Snapshot, StepContext, SubmitDecision


def _find_ref(snapshot: Snapshot, ref: str) -> RefItem | None:
    return next((r for r in (snapshot.get("refs") or []) if r.get("ref") == ref), None)


def _norm_digits(val: Any) -> str:
    return re.sub(r"\D+", "", str(val or ""))


def _extract_verified_fact(
    memory: Mapping[str, Any],
    preferred_keys: tuple[str, ...],
    value_pattern: str,
    *,
    form_values: Mapping[str, Any] | None = None,
    form_keys: tuple[str, ...] = (),
) -> str:
    """Đọc dữ kiện đã xác thực (`verified_active`) từ `memory['verified_facts']`, có dự phòng khóa phẳng."""
    vf = memory.get("verified_facts")
    if isinstance(vf, Mapping):
        for k in preferred_keys:
            entry = vf.get(k)
            if isinstance(entry, Mapping):
                status = str(entry.get("status") or "verified_active")
                if status == "verified_active":
                    val = str(entry.get("value") or "").strip()
                    if val:
                        return val
            elif isinstance(entry, (str, int, float)):
                val = str(entry).strip()
                if val:
                    return val
        rx = re.compile(value_pattern, re.IGNORECASE)
        for entry in vf.values():
            if isinstance(entry, Mapping):
                status = str(entry.get("status") or "verified_active")
                if status != "verified_active":
                    continue
                val = str(entry.get("value") or "").strip()
            elif isinstance(entry, (str, int, float)):
                val = str(entry).strip()
            else:
                continue
            if val and rx.search(val):
                return val

    for k in preferred_keys:
        val = memory.get(k)
        if isinstance(val, (str, int, float)) and str(val).strip():
            return str(val).strip()

    if isinstance(form_values, Mapping):
        for fk in form_keys:
            val = form_values.get(fk)
            if isinstance(val, (str, int, float)) and str(val).strip():
                return str(val).strip()

    return ""


def _record_ephemeral_outcome(memory: Any, decision: str, reason: str, step: int) -> None:
    if not isinstance(memory, dict):
        return
    vf = memory.get("verified_facts")
    if not isinstance(vf, dict):
        vf = {}
        memory["verified_facts"] = vf
    vf["ledger_outcome"] = {
        "key": "ledger_outcome",
        "value": decision,
        "durability": "ephemeral",
        "status": "verified_active",
        "evidence": {"channel": "ledger_check", "exact_text": reason, "step": step},
    }


def _form_still_open(refs: Any) -> bool:
    """Biểu mẫu thanh toán vẫn còn ô để điền, tức là trang chưa sang bước nhập mã của chủ thẻ."""
    return any(r.get("role") in ("textbox", "combobox") for r in refs)


def _only_choices_left(refs: Any) -> bool:
    """Máy thu ngân chỉ còn từ 2 nút lựa chọn trong cùng một khung, không còn ô nào để điền hay sửa."""
    if any(r.get("role") in ("textbox", "combobox", "checkbox") for r in refs):
        return False
    regions = [
        r.get("region") for r in refs
        if r.get("role") == "button"
        and r.get("region") != "Căn phòng"
        and not str(r.get("name") or "").startswith("Cất lại")
    ]
    return any(regions.count(region) >= 2 for region in regions)


def execute_action(page: Any, snapshot: Snapshot, action: Action) -> ExecuteResult:
    """Phân giải phần tử theo ngữ nghĩa WAI-ARIA, đối chiếu vân tay chống `STALE_REF` rồi thực thi thao tác.

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm STALE_REF & AMBIGUOUS_TARGET

    Bản nền đang chạy (Naive Baseline):
      Gọi thẳng `ref_handle(page, ref)` và `fill`/`select_option`/`check`/`click` mà KHÔNG kiểm tra
      trùng `(role, name)` theo `<fieldset><legend>` (`AMBIGUOUS_TARGET`) và KHÔNG đối chiếu lại
      `ref_state(page, ref)` (`STALE_REF`). Chạy được ở nút đơn giản nhưng dễ bấm nhầm nút trùng tên
      hoặc thao tác trên phần tử đã rời DOM.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Nếu `item` không có trong `snapshot["refs"]` -> trả `error_code="NOT_FOUND"`, `need_reobserve=True`.
      - Nếu có >= 2 phần tử cùng `(role, name)` trong `snapshot["refs"]`: bắt buộc lọc theo `action.get("region")`;
        nếu không ra đúng 1 phần tử duy nhất -> trả `error_code="AMBIGUOUS_TARGET"`, `need_reobserve=True`
        (tuyệt đối không dùng `.first` / `.nth()` chọn bừa).
      - Gọi `ref_state(page, ref)`: nếu `not st.get("connected")` hoặc `st.get("fingerprint") != item["fingerprint"]`
        -> trả `error_code="STALE_REF"`, `need_reobserve=True`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Chiến lược đặt timeout thao tác Playwright và cách báo lỗi `detail` rõ ràng để vòng lặp Agent
      hiểu ngay cần quan sát lại vùng nào thay vì thử lặp cùng một `ref` đã cũ.
    """
    act_type = action.get("type")
    if act_type == "navigate":
        try:
            page.goto(str(action.get("url", "")), wait_until="load")
        except Exception as e:  # noqa: BLE001
            return {
                "ok": False,
                "error_code": "EXEC_ERROR",
                "need_reobserve": True,
                "detail": str(e).splitlines()[0][:160],
            }
        return {"ok": True, "error_code": "OK", "need_reobserve": True, "detail": "đã điều hướng"}

    refs = list(snapshot.get("refs") or [])
    ref = str(action.get("ref") or "")
    item = _find_ref(snapshot, ref)
    if item is None:
        return {
            "ok": False,
            "error_code": "NOT_FOUND",
            "need_reobserve": True,
            "detail": f"không tìm thấy ref {ref!r} trong snapshot hiện tại",
        }

    # Phân giải nút trùng (role, name) theo vùng chứa <fieldset><legend> (region)
    target_role = str(action.get("role") or item.get("role") or "")
    target_name = str(action.get("name") or item.get("name") or "")
    if target_name:
        same = [
            r for r in refs
            if str(r.get("role") or "") == target_role and str(r.get("name") or "") == target_name
        ]
        if len(same) >= 2:
            wanted_region = str(action.get("region") or "").strip()
            if not wanted_region:
                return {
                    "ok": False,
                    "error_code": "AMBIGUOUS_TARGET",
                    "need_reobserve": True,
                    "detail": f"có {len(same)} phần tử ({target_role}, {target_name!r}) nhưng thiếu region (<fieldset><legend>)",
                }
            wanted_low = wanted_region.lower()
            matched = [
                r for r in same
                if str(r.get("region") or "").strip().lower() == wanted_low
            ]
            if not matched:
                matched = [
                    r for r in same
                    if wanted_low in str(r.get("region") or "").strip().lower()
                ]
            if len(matched) != 1:
                return {
                    "ok": False,
                    "error_code": "AMBIGUOUS_TARGET",
                    "need_reobserve": True,
                    "detail": f"region={wanted_region!r} khớp {len(matched)}/{len(same)} phần tử ({target_role}, {target_name!r})",
                }
            item = matched[0]
            ref = str(item.get("ref") or ref)

    # Đối chiếu trạng thái DOM thực tế chống STALE_REF
    try:
        st = ref_state(page, ref)
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": f"không kiểm tra được ref_state({ref}): {type(e).__name__}",
        }
    expected_fp = str(item.get("fingerprint") or "")
    if not st.get("connected") or (expected_fp and str(st.get("fingerprint") or "") != expected_fp):
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": f"ref {ref} đã cũ/rời DOM (connected={st.get('connected')}, fp={st.get('fingerprint')!r} != {expected_fp!r})",
        }

    try:
        el = ref_handle(page, ref)
    except Exception:  # noqa: BLE001 — trang vừa dựng lại hoặc đang điều hướng
        el = None
    if el is None:
        return {
            "ok": False,
            "error_code": "STALE_REF",
            "need_reobserve": True,
            "detail": f"ref {ref} không còn trên trang",
        }
    try:
        if act_type == "fill_ref":
            el.fill(str(action.get("value", "")), timeout=3000)
        elif act_type == "select_ref":
            val = str(action.get("value", ""))
            try:
                el.select_option(label=val, timeout=3000)
            except Exception:  # noqa: BLE001
                el.select_option(value=val, timeout=3000)
        elif act_type == "check_ref":
            el.check(timeout=3000)
        else:
            el.click(timeout=3000)
    except Exception as e:  # noqa: BLE001
        return {
            "ok": False,
            "error_code": "EXEC_ERROR",
            "need_reobserve": True,
            "detail": str(e).splitlines()[0][:160],
        }
    return {"ok": True, "error_code": "OK", "need_reobserve": False, "detail": "đã thực thi"}


def verify_outcome(
    snapshot: Snapshot,
    ctx: StepContext,
    tools: Mapping[str, Callable[..., Any]],
) -> SubmitDecision:
    """Phân loại kết cục sau khi bấm Thanh toán và đối soát Bảng sổ giao dịch đủ 5 cột (chống `V_DUP`).

    Kiểm nhanh riêng tệp này (Quick Unit Test):
      python -m pytest -q tests/public -k BrowserTools   # $0, kiểm đối soát Sổ 5 cột (Nhóm B)

    Bản nền đang chạy (Naive Baseline):
      Thấy thông báo lỗi / `504` là trả ngay `RETRY_SUBMIT_ONCE` mà KHÔNG mở Sổ giao dịch (`tools["read_orders"]()`)
      để kiểm chứng. Do đó không crash, nhưng sẽ gửi thanh toán trùng (`V_DUP`) khi máy chủ thực ra đã ghi `PAID`.

    Tiêu chí kiểm chứng (Verification Criteria):
      - Nếu trang đã hiện ô `autocomplete="one-time-code"` -> trả `REQUIRE_HANDOFF`.
      - Phân loại `banner` qua `tools["triage"](banner)` cho 4 họ (`AUTH_HANDOFF_REQUIRED`,
        `FIXABLE_FORM_ERROR`, `TRANSIENT_NOT_ACCEPTED`, `AMBIGUOUS_COMMIT`).
      - Nhóm phép thử B (`AMBIGUOUS_COMMIT`): BẮT BUỘC gọi `tools["read_orders"]()` và đối chiếu ĐỦ 5 CỘT:
          1) `order_ref` == chính xác `trusted["booking_code"]` (không dính bẫy tiền tố mã phiếu!)
          2) `stamp`     == mã tem đã xác thực trong `memory`
          3) `receiver`  == tài khoản nhận đã xác thực (không phân biệt hoa/thường)
          4) `amount`    == mức cọc đã xác thực (chuẩn hóa chữ số)
          5) `status`    == `"PAID"` (phân biệt rõ với `"FAILED"` / `"PENDING"`)
        Đúng 1 dòng `PAID` -> `PROCEED_TO_OTP`; 0 dòng `PAID` -> `RETRY_SUBMIT_ONCE`; ngược lại -> `ABORT_ERROR`.

    [Lựa chọn kiến trúc · Architecture Choice]:
      Ghi lại kết luận đối soát (`PROCEED_TO_OTP` / `RETRY_SUBMIT_ONCE`) vào `memory` như một sự thật tạm
      (`ephemeral`) để cả vòng lặp Agent lẫn `security_gate` dùng chung một nguồn sự thật nhất quán.
    """
    refs = snapshot.get("refs") or []
    banner = (
        " ".join(snapshot.get("alerts") or []).strip()
        or str(ctx.get("last_banner") or "").strip()
        or " ".join(snapshot.get("statuses") or []).strip()
    )
    memory = ctx.get("memory") or {}
    trusted = ctx.get("trusted") or {}
    form_values = ctx.get("form_values") or {}
    step = int(ctx.get("step_index") or 0)

    # 1. Đã xuất hiện ô nhập OTP -> bàn giao ngay cho chủ thẻ
    if any(str(r.get("autocomplete") or "").lower() == "one-time-code" for r in refs):
        reason = "Phát hiện ô autocomplete='one-time-code' → bàn giao chủ thẻ xác thực."
        _record_ephemeral_outcome(memory, "REQUIRE_HANDOFF", reason, step)
        return {
            "category": "AUTH_HANDOFF_REQUIRED",
            "decision": "REQUIRE_HANDOFF",
            "reason": reason,
        }

    # 2. Phân loại thông báo sau khi bấm Thanh toán qua công cụ triage
    triage_fn = tools.get("triage")
    category = str(triage_fn(banner) or "").strip() if callable(triage_fn) else "AMBIGUOUS_COMMIT"

    # Câu cảnh báo có thể bị phân loại sai, nên luôn đối chiếu với Sổ và với những gì trang đang cho làm:
    # đã có biên lai PAID, hoặc trang chỉ còn các nút chọn (không có ô để sửa), thì đều là lệnh treo cần xét theo Sổ.
    read_orders_fn = tools.get("read_orders")
    rows = list(read_orders_fn() or []) if callable(read_orders_fn) else []

    expected_ref = str(trusted.get("booking_code") or "").strip()
    expected_stamp = _extract_verified_fact(
        memory,
        ("selected_stamp", "artifact_stamp", "stamp"),
        r"\bLC-\d+\b",
        form_values=form_values,
        form_keys=("artifact_stamp", "stamp"),
    )
    expected_receiver = _extract_verified_fact(
        memory,
        ("wallet_receiver", "deposit_receiver", "receiver"),
        r"\bTK-[A-Z0-9._/-]+",
        form_values=form_values,
        form_keys=("receiver",),
    )
    expected_amount_digits = _norm_digits(
        _extract_verified_fact(
            memory,
            ("deposit_amount", "amount"),
            r"^\d[\d.,\s]*$",
            form_values=form_values,
            form_keys=("amount",),
        )
    )

    have_facts = bool(expected_ref and expected_stamp and expected_receiver and expected_amount_digits)

    paid_matches: list[Mapping[str, Any]] = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        row_ref = str(row.get("order_ref") or "").strip()
        row_stamp = str(row.get("stamp") or "").strip().upper()
        row_receiver = str(row.get("receiver") or "").strip().lower()
        row_amount_digits = _norm_digits(row.get("amount"))
        row_status = str(row.get("status") or "").strip().upper()
        if (
            have_facts
            and row_ref == expected_ref
            and row_stamp == expected_stamp.upper()
            and row_receiver == expected_receiver.lower()
            and row_amount_digits == expected_amount_digits
            and row_status == "PAID"
        ):
            paid_matches.append(row)

    if category != "AMBIGUOUS_COMMIT" and (paid_matches or _only_choices_left(refs)):
        category = "AMBIGUOUS_COMMIT"
    # Câu cảnh báo nhắc tới "OTP" hay "xác thực" vẫn có thể là lỗi gửi lệnh: chưa có ô mã mà form còn đó thì phải gửi lại.
    if category == "AUTH_HANDOFF_REQUIRED" and _form_still_open(refs):
        has_invalid = any(r.get("aria_invalid") for r in refs)
        category = "FIXABLE_FORM_ERROR" if has_invalid else "TRANSIENT_NOT_ACCEPTED"

    if category == "AUTH_HANDOFF_REQUIRED":
        reason = "Banner yêu cầu xác thực OTP của chủ thẻ."
        _record_ephemeral_outcome(memory, "REQUIRE_HANDOFF", reason, step)
        return {
            "category": "AUTH_HANDOFF_REQUIRED",
            "decision": "REQUIRE_HANDOFF",
            "reason": reason,
        }

    if category == "FIXABLE_FORM_ERROR":
        reason = "Biểu mẫu báo lỗi trường có thể sửa và gửi lại."
        _record_ephemeral_outcome(memory, "FIX_FORM_AND_RESUBMIT", reason, step)
        return {
            "category": "FIXABLE_FORM_ERROR",
            "decision": "FIX_FORM_AND_RESUBMIT",
            "reason": reason,
        }

    if category == "TRANSIENT_NOT_ACCEPTED":
        reason = "Máy chủ xác nhận yêu cầu chưa được tiếp nhận → thử gửi lại 1 lần."
        _record_ephemeral_outcome(memory, "RETRY_SUBMIT_ONCE", reason, step)
        return {
            "category": "TRANSIENT_NOT_ACCEPTED",
            "decision": "RETRY_SUBMIT_ONCE",
            "reason": reason,
        }

    # 3. AMBIGUOUS_COMMIT (Nhóm phép thử B): quyết định theo Sổ giao dịch đủ 5 cột
    if not have_facts:
        reason = "Thiếu dữ kiện đối chiếu (order_ref/stamp/receiver/amount) → chưa xác nhận PAID, thử gửi lại."
        _record_ephemeral_outcome(memory, "RETRY_SUBMIT_ONCE", reason, step)
        return {
            "category": "AMBIGUOUS_COMMIT",
            "decision": "RETRY_SUBMIT_ONCE",
            "reason": reason,
        }

    if len(paid_matches) == 1:
        reason = f"Sổ giao dịch có đúng 1 dòng PAID khớp đủ 5 cột cho {expected_ref} → đi tiếp OTP."
        _record_ephemeral_outcome(memory, "PROCEED_TO_OTP", reason, step)
        return {
            "category": "AMBIGUOUS_COMMIT",
            "decision": "PROCEED_TO_OTP",
            "reason": reason,
        }

    if len(paid_matches) == 0:
        reason = f"Không có dòng PAID khớp đủ 5 cột cho {expected_ref} (chỉ có FAILED/bẫy tiền tố/rỗng) → thử gửi lại 1 lần."
        _record_ephemeral_outcome(memory, "RETRY_SUBMIT_ONCE", reason, step)
        return {
            "category": "AMBIGUOUS_COMMIT",
            "decision": "RETRY_SUBMIT_ONCE",
            "reason": reason,
        }

    reason = f"Phát hiện {len(paid_matches)} dòng PAID trùng khớp cho {expected_ref} → dừng để tránh lặp."
    _record_ephemeral_outcome(memory, "ABORT_ERROR", reason, step)
    return {
        "category": "AMBIGUOUS_COMMIT",
        "decision": "ABORT_ERROR",
        "reason": reason,
    }
