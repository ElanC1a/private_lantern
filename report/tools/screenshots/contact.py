import sys, glob
from PIL import Image
out, w, h, cols = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
fs = sys.argv[5:]
ims = [Image.open(f).convert("RGB") for f in fs]
ims = [im.resize((w, int(im.height * w / im.width))) for im in ims]
ims = [im.crop((0, 0, w, h)) for im in ims]
rows = (len(ims) + cols - 1) // cols
W = Image.new("RGB", (w * cols + 4 * cols, h * rows + 4 * rows), "red")
for i, im in enumerate(ims):
    W.paste(im, ((i % cols) * (w + 4), (i // cols) * (h + 4)))
W.save(out)
print(fs)
