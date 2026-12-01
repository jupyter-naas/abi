"""File sizes as people read them, shared by the board (attached files), task listings and briefs."""

KB = 1024
MB = 1024 * KB


def human_size(size: int) -> str:
    """'0 B', '1.5 KB', '176 KB', '26.3 MB': a decimal below 10 KB and below 100 MB, where it tells sizes apart."""
    for unit, scale in (("MB", MB), ("KB", KB)):
        if size >= scale:
            value = size / scale
            text = (
                f"{value:.1f}"
                if value < 10 or unit == "MB" and value < 100
                else f"{value:.0f}"
            )
            return f"{text.removesuffix('.0')} {unit}"
    return f"{size} B"
