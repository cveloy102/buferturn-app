"""Build the Windows representations of Sasha's approved 'Copies' brand artwork."""
from hashlib import sha256
from pathlib import Path
from PIL import Image, ImageDraw

app = Path(__file__).resolve().parent.parent / "App"
source = app / "Brand" / "BuferTURN-1.png"
assert sha256(source.read_bytes()).hexdigest() == "85ef1e4210a218c0d384af70f3d7f5cff91c8745d74c44e7355d796f186f5e2b"
art = Image.open(source).convert("RGBA")
assert art.size == (512, 512)
art.save(app / "BuferTURN.ico", sizes=[(n,n) for n in (16,20,24,32,40,48,64,96,128,256)])

# The same cream/red mark, slightly enlarged for 16--32 px in the tray.
# Reapply the approved silhouette so the extra contrast keeps rounded corners.
tray = art.crop((80, 71, 432, 423)).resize((128, 128), Image.Resampling.LANCZOS)
tray.putalpha(art.resize((128, 128), Image.Resampling.LANCZOS).getchannel("A"))
sizes = [(n,n) for n in (16,20,24,32,40,48,64,128)]
tray.save(app / "Brand" / "Tray.ico", sizes=sizes)
copied = tray.copy()
pen = ImageDraw.Draw(copied)
pen.ellipse((83, 84, 121, 122), fill="#101010", outline="#8CDBAD", width=2)
pen.line([(91, 103), (98, 111), (112, 94)], fill="#8CDBAD", width=5, joint="curve")
copied.save(app / "Brand" / "TrayCopied.ico", sizes=sizes)

# Validate that each derivative contains the intended DPI sizes.
assert Image.open(app / "BuferTURN.ico").ico.sizes() == {(n,n) for n in (16,20,24,32,40,48,64,96,128,256)}
for name in ("Tray.ico", "TrayCopied.ico"):
    assert Image.open(app / "Brand" / name).ico.sizes() == set(sizes)
print("Approved PNG SHA-256 and all application/tray ICO sizes verified.")