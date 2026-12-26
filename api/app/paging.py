PAGE = 25
MOST = 100


def bounds(offset, limit) -> tuple[int, int]:
    return max(0, int(offset)), max(1, min(int(limit), MOST))


def cut(rows: list, offset, limit) -> dict:
    start, size = bounds(offset, limit)
    return {"items": rows[start:start + size], "total": len(rows)}


def like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
