"use client";

export async function squarePhoto(file: File, side = 320): Promise<Blob> {
  const url = URL.createObjectURL(file);
  try {
    const img = await new Promise<HTMLImageElement>((ok, no) => {
      const i = new Image();
      i.onload = () => ok(i);
      i.onerror = () => no(new Error("not-an-image"));
      i.src = url;
    });
    const cut = Math.min(img.naturalWidth, img.naturalHeight);
    if (!cut) throw new Error("not-an-image");
    const c = document.createElement("canvas");
    c.width = c.height = side;
    const g = c.getContext("2d")!;
    g.fillStyle = "#FFFFFF";
    g.fillRect(0, 0, side, side);
    g.drawImage(img, (img.naturalWidth - cut) / 2, (img.naturalHeight - cut) / 2, cut, cut, 0, 0, side, side);
    return await new Promise<Blob>((ok, no) => c.toBlob((b) => (b ? ok(b) : no(new Error("not-an-image"))), "image/jpeg", 0.88));
  } finally {
    URL.revokeObjectURL(url);
  }
}
