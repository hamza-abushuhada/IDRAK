export function waNumber(raw: string | null | undefined): string {
  const latin = (raw || "").replace(/[٠-٩]/g, (d) => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)));
  const digits = latin.replace(/\D/g, "").replace(/^00/, "");
  if (/^0?7[789]\d{7}$/.test(digits)) return `962${digits.replace(/^0/, "")}`;
  if (/^9620?7[789]\d{7}$/.test(digits)) return `962${digits.slice(3).replace(/^0/, "")}`;
  return digits.startsWith("0") || digits.length < 8 || digits.length > 15 ? "" : digits;
}

export const waLink = (text: string, phone?: string | null) => `https://wa.me/${waNumber(phone)}?text=${encodeURIComponent(text)}`;

export function openLater(): (url: string) => boolean {
  const w = window.open("", "_blank");
  if (w) w.opener = null;
  return (url) => {
    if (!w || w.closed) return false;
    if (url) w.location.href = url; else w.close();
    return true;
  };
}
