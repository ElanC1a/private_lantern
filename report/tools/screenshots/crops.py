from PIL import Image
import os
R, F = "raw/", "final/"
O = os.environ.get("FIGURES_DIR", os.path.join(os.path.dirname(__file__), "..", "..", "paper", "figures")) + "/"  # report/paper/figures
def crop(src, dst, box=None):
    im = Image.open(src).convert("RGB")
    if box: im = im.crop(tuple(int(v * 2) for v in box))
    im.save(O + dst, optimize=True); print(dst, im.size)
crop(F + "viewer-tent.png", "viewer.png")
crop(F + "viewer.png", "viewer-seminar.png")
crop(F + "viewer-dark.png", "viewer-dark.png")
crop(F + "newscan-ar.png", "newscan.png")
crop(F + "newscan-live.png", "newscan-live.png")
crop(F + "newscan-de-dark.png", "newscan-de-dark.png")
crop(R + "newscan-phone-live.png", "newscan-phone.png")
crop(R + "live-hud-phone.png", "live-hud.png")
crop(R + "live-hud-phone-de.png", "live-hud-de.png")
crop(R + "help-ar-phone.png", "help-ar.png")
crop(R + "help-live-phone.png", "help-live.png")
crop(R + "drag-desk.png", "myscans.png", (160, 50, 1260, 720))
crop(R + "drag-desk-rest.png", "myscans-list.png", (160, 50, 1260, 720))
crop(R + "empty-desk.png", "empty.png", (560, 100, 1060, 620))
crop(R + "empty-desk-dark.png", "empty-dark.png", (560, 100, 1060, 620))
crop(R + "failed-desk.png", "failed.png", (270, 70, 1330, 620))
crop(R + "notfound-phone.png", "notfound.png")
crop(R + "notfound-desk.png", "notfound-desk.png", (440, 80, 1160, 1000))
crop(R + "welcome-desk.png", "welcome.png", (300, 300, 1300, 800))
crop(R + "viewer-de-phone.png", "viewer-de-phone.png", (0, 0, 390, 844))
