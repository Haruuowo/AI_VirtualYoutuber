# Plain Python (needs Pillow): several renders side by side with a label each, to look at in one go.
#   python contact_sheet.py out.png "label=still_0.png" "label=still_1.png" ...   [--cols 4] [--crop l,t,r,b as 0..1] [--width 1800]
import sys
from PIL import Image, ImageDraw, ImageFont

args = sys.argv[1:]
cols, crop, width = 4, None, 0
if "--width" in args:
    i = args.index("--width"); width = int(args[i + 1]); del args[i:i + 2]
if "--cols" in args:
    i = args.index("--cols"); cols = int(args[i + 1]); del args[i:i + 2]
if "--crop" in args:
    i = args.index("--crop"); crop = [float(v) for v in args[i + 1].split(",")]; del args[i:i + 2]
out, items = args[0], [a.split("=", 1) if "=" in a else ["", a] for a in args[1:]]
try: font = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 18)
except OSError: font = ImageFont.load_default()
ims = []
for label, path in items:
    im = Image.open(path).convert("RGB")
    if crop:
        w, h = im.size
        im = im.crop((int(w * crop[0]), int(h * crop[1]), int(w * crop[2]), int(h * crop[3])))
    ims.append((label, im))
cw, ch = ims[0][1].size
rows = -(-len(ims) // cols)
sheet = Image.new("RGB", (cw * min(cols, len(ims)), ch * rows), "white")
d = ImageDraw.Draw(sheet)
for i, (label, im) in enumerate(ims):
    x, y = (i % cols) * cw, (i // cols) * ch
    sheet.paste(im, (x, y))
    if label:
        d.rectangle([x, y, x + 12 + int(d.textlength(label, font=font)), y + 26], fill="white")
        d.text((x + 6, y + 2), label, fill=(20, 20, 20), font=font)
if width and sheet.size[0] > width:
    sheet = sheet.resize((width, round(sheet.size[1] * width / sheet.size[0])), Image.LANCZOS)
sheet.save(out)
print("sheet", out, sheet.size)
