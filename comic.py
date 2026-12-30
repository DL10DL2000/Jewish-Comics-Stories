import glob, json, os, re, requests
from google import genai
from google.genai import types
from pdf2image import convert_from_path
from PIL import Image, ImageDraw, ImageFont, features

os.makedirs("Comics_Raw", exist_ok=True)
os.makedirs("Comics_Hebrew", exist_ok=True)

q = os.environ.get("QUERY", "adventure comic")
max_pages = int(os.environ.get("PAGES", "3"))

HOST = "archive.org"
SEARCH_API = "https://" + HOST + "/advancedsearch.php"
META_API = "https://" + HOST + "/metadata/"
DL_API = "https://" + HOST + "/download/"

r = requests.get(SEARCH_API, params={
    "q": f'({q}) AND mediatype:texts AND (subject:comic OR subject:comics)',
    "fl[]": ["identifier"], "rows": 20, "output": "json"
}, timeout=60).json()

item_ids = [d["identifier"] for d in r.get("response", {}).get("docs", [])]
client = genai.Client()
fonts = glob.glob("/usr/share/fonts/**/Heebo*Bold*.ttf", recursive=True)
font_path = fonts[0] if fonts else "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
has_raqm = features.check("raqm")

def fix_heb(s):
    return s if has_raqm else s[::-1]

def wrap_text(draw, text, font, max_w):
    lines, cur = [], ""
    for word in text.split():
        cand = (cur + " " + word).strip()
        if draw.textbbox((0, 0), fix_heb(cand), font=font)[2] <= max_w or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines

for item_id in item_ids:
    meta = requests.get(META_API + item_id, timeout=60).json()
    pdfs = [f for f in meta.get("files", []) if f["name"].lower().endswith(".pdf")]
    if not pdfs:
        continue
    pdf_name = sorted(pdfs, key=lambda f: int(f.get("size", 0)), reverse=True)[0]["name"]
    pdf_path = os.path.join("Comics_Raw", os.path.basename(pdf_name))
    with requests.get(DL_API + item_id + "/" + pdf_name, stream=True, timeout=180) as resp:
        with open(pdf_path, "wb") as out:
            for chunk in resp.iter_content(1024 * 256):
                out.write(chunk)

    pages = convert_from_path(pdf_path, first_page=1, last_page=max_pages, dpi=180)
    if not pages:
        continue

    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", item_id)[:30]
    out_dir = os.path.join("Comics_Hebrew", slug)
    os.makedirs(out_dir, exist_ok=True)
    translated = []

    for idx, img in enumerate(pages, 1):
        img = img.convert("RGB")
        w, h = img.size
        prompt = "Find all speech bubbles and captions. Translate to natural clear Hebrew. Return ONLY a JSON list of objects with keys 'box_2d' [ymin,xmin,ymax,xmax] (0-1000) and 'hebrew'."
        resp = client.models.generate_content(
            model="gemini-2.5-flash", contents=[img, prompt],
            config=types.GenerateContentConfig(response_mime_type="application/json")
        )
        bubbles = json.loads(resp.text)
        draw = ImageDraw.Draw(img)
        font = ImageFont.truetype(font_path, max(18, int(w / 55)))
        lh = int(max(18, int(w / 55)) * 1.3)

        for b in bubbles:
            box = b.get("box_2d")
            heb = (b.get("hebrew") or "").strip()
            if not box or len(box) != 4 or not heb:
                continue
            ymin, xmin, ymax, xmax = [float(v) for v in box]
            x1, y1, x2, y2 = int(xmin*w/1000), int(ymin*h/1000), int(xmax*w/1000), int(ymax*h/1000)
            lines = wrap_text(draw, heb, font, max(20, (x2 - x1) - 10))
            need_h = len(lines) * lh + 10
            if need_h > (y2 - y1):
                y2 = min(h, y1 + need_h)
            draw.rounded_rectangle([x1, y1, x2, y2], radius=12, fill="white", outline="black", width=2)
            y = y1 + 5
            for line in lines:
                t = fix_heb(line)
                tw = draw.textbbox((0, 0), t, font=font)[2]
                draw.text((max(x1 + 5, x2 - 5 - tw), y), t, fill="black", font=font)
                y += lh

        img.save(os.path.join(out_dir, f"page_{idx}.jpg"), "JPEG", quality=90)
        translated.append(img)

    translated[0].save(os.path.join(out_dir, f"{slug}_hebrew.pdf"), "PDF", save_all=True, append_images=translated[1:])
    print("Finished:", slug)
    break
