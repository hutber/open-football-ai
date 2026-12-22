"""A small synthetic football pitch for FFmpeg integration tests."""


def moving_ball(rate):
    return (
        f"[pitch];color=white:s=6x6:r={rate}[ball];"
        "[pitch][ball]overlay=x='W/2+W/3*sin(t*2)':y='H*0.61':shortest=1"
    )


def pitch_source(size="320x180", rate=25, kit="blue", seconds=None, *, live=True):
    def box(x, y, w, h, colour="white", thickness="fill"):
        return f"drawbox=x={x}:y={y}:w={w}:h={h}:c={colour}:t={thickness}"

    duration = "" if seconds is None else f":d={seconds}"
    filters = [
        f"color=0x458b37:s=320x180:r={rate}{duration}",
        box(10, 10, 300, 160, thickness=2),
        box(159, 10, 2, 160),
        box(10, 43, 45, 94, thickness=2),
        box(265, 43, 45, 94, thickness=2),
        box(2, 75, 10, 30, thickness=2),
        box(308, 75, 10, 30, thickness=2),
    ]
    for x, y in [(32, 90), (70, 67), (100, 115), (112, 39), (125, 132), (133, 83), (150, 69)]:
        filters.extend([box(x, y, 5, 9, kit), box(320 - x, 180 - y, 5, 9)])
    action = moving_ball(rate) if live else ""
    return ",".join(filters) + action + f",scale={size.replace('x', ':')}"
