import { FileSpreadsheet, FolderOpen, Globe, MessageCircle, ReceiptText, ShoppingCart } from "lucide-react";

const ICONS = { loyverse: ReceiptText, folder: FolderOpen, woocommerce: ShoppingCart, website: Globe, whatsapp: MessageCircle, files: FileSpreadsheet };

export function MethodIcon({ method, size = 20, className }: { method: string; size?: number; className?: string }) {
  const Icon = ICONS[method as keyof typeof ICONS] ?? Globe;
  return <Icon size={size} className={className} aria-hidden />;
}
