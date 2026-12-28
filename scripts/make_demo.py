"""Generate clearly synthetic test photos without touching any user photographs."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter


def main():
    folder = Path(__file__).resolve().parents[1] / "artifacts" / "demo-photos"
    folder.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (1800, 1200), "#aec2d0")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 750, 1800, 1200), fill="#5c7b66")
    draw.ellipse((1170, 150, 1390, 370), fill="#f6deb2")
    draw.polygon([(180, 770), (630, 210), (1130, 770)], fill="#718091")
    draw.polygon([(630, 210), (450, 450), (760, 390)], fill="#e4e8e6")
    for x in range(150, 1700, 110):
        draw.rectangle((x, 830, x + 35, 1000), fill="#354e42")
        draw.ellipse((x - 28, 760, x + 70, 870), fill="#3c6251")
    draw.text((70, 70), "SYNTHETIC TEST IMAGE / FrameShift", fill="#1e3446", font_size=40)
    image.save(folder / "01-landscape.jpg", quality=95)
    image.save(folder / "02-landscape-copy.jpg", quality=78)
    image.filter(ImageFilter.GaussianBlur(6)).save(folder / "03-landscape-soft.jpg")
    ImageEnhance.Brightness(image).enhance(2.4).save(folder / "04-landscape-bright.jpg")
    ImageEnhance.Brightness(image).enhance(0.04).save(folder / "05-landscape-dark.jpg")
    still = Image.new("RGB", (1800, 1200), "#3f313b")
    drawing = ImageDraw.Draw(still)
    drawing.rectangle((0, 800, 1800, 1200), fill="#967963")
    drawing.ellipse((650, 250, 1160, 920), fill="#77a18c")
    drawing.rectangle((820, 160, 980, 450), fill="#77a18c")
    drawing.text((70, 70), "SYNTHETIC STILL LIFE", fill="#ead9c9", font_size=40)
    still.save(folder / "06-still-life.jpg")
    print(folder)


if __name__ == "__main__":
    main()
