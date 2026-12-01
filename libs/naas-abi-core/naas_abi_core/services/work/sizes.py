"""File sizes as people read them, shared by the board (attached files), task listings and briefs."""

KB = 1024
MB = 1024 * KB


def _number(value: float, decimals_below: int) -> str:
    """One decimal below `decimals_below`, none from it, and no `.0`."""
    text = f"{value:.1f}" if value < decimals_below else f"{value:.0f}"
    return text.removesuffix(".0")


def human_size(size: int) -> str:
    """'0 B', '1.5 KB', '176 KB', '26.3 MB': a decimal below 10 KB and below 100 MB, where it tells sizes apart. The
    unit is chosen after the rounding: a size that rounds to 1024 KB reads '1 MB'."""
    if size < KB:
        return f"{size} B"
    kilobytes = _number(size / KB, 10)
    if size < MB and float(kilobytes) < 1024:
        return f"{kilobytes} KB"
    return f"{_number(size / MB, 100)} MB"
