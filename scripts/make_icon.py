"""Build the app's simple geometric icon from code (no external artwork)."""

from pathlib import Path

from PIL import Image, ImageDraw

root = Path(__file__).resolve().parents[1] / "src" / "frameshift" / "resources"
root.mkdir(parents=True, exist_ok=True)
icon = Image.new("RGBA", (1024, 1024))
draw = ImageDraw.Draw(icon)
draw.rounded_rectangle((20, 20, 1004, 1004), radius=220, fill="#151e26")
draw.rounded_rectangle((155, 150, 725, 720), radius=55, fill="#30473f", outline="#79d7b0", width=28)
draw.rounded_rectangle((300, 300, 870, 870), radius=55, fill="#1c302b", outline="#a4f0ce", width=28)
draw.ellipse((660, 395, 760, 495), fill="#a4f0ce")
draw.polygon(((365, 765), (510, 525), (625, 675), (710, 570), (820, 765)), fill="#79d7b0")
icon.save(root / "frameshift.png")
icon.save(
    root / "frameshift.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
)
icon.save(root / "frameshift.icns")
