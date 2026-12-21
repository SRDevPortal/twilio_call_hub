from frappe.utils import cint, now_datetime

STATUS = {
    "queued": "Queued",
    "initiated": "Initiated",
    "ringing": "Ringing",
    "in-progress": "Connected",
    "completed": "Completed",
    "failed": "Failed",
    "busy": "Busy",
    "no-answer": "No Answer",
    "canceled": "Cancelled",
}
FINAL = frozenset(("Completed", "Failed", "Busy", "No Answer", "Cancelled"))
ORDER = ("Initiated", "Queued", "Ringing", "Connected")


def advance(row, status, duration=None, sequence=None, authoritative=False):
    target = STATUS.get(status)
    if not target:
        return False
    if row.status in FINAL:
        if target not in FINAL or (row.status != target and not authoritative):
            return False
        if target == row.status and (
            target != "Completed" or cint(duration) <= cint(row.duration)
        ):
            return False
    elif target not in FINAL:
        if ORDER.index(target) < ORDER.index(row.status):
            return False
        if sequence is not None and cint(sequence) <= cint(row.sequence):
            return False
    if sequence is not None:
        row.sequence = max(cint(sequence), cint(row.sequence))
    row.status, row.provider_status = target, status
    if target == "Connected":
        row.answer_time = row.answer_time or now_datetime()
    if target in FINAL:
        if target != "Completed":
            row.answer_time = None
        row.end_time = row.end_time or now_datetime()
        row.duration = max(0, cint(duration)) if target == "Completed" else 0
    return True
