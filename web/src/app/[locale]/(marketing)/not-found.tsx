"use client";
import Link from "next/link";
import { Button } from "@/components/ui";
import { lh } from "@/components/marketing/copy";
import { Arrow, Container, linkCls } from "@/components/marketing/primitives";
import { useCopy } from "@/components/marketing/use-copy";

export default function NotFound() {
  const { c, locale } = useCopy();
  const n = c.notFound;
  const links = [["/connect", c.nav.connect], ["/health-check", c.nav.healthCheck], ["/pricing", c.nav.pricing], ["/solutions", c.nav.solutions]];
  return (
    <Container className="py-20 sm:py-28">
      <p className="num text-[84px] leading-none text-terra sm:text-[120px]">{n.code}</p>
      <h1 className="mt-6 font-serif text-[36px] leading-tight text-ink sm:text-[48px] rtl:font-semibold rtl:leading-[1.4]">{n.title}</h1>
      <p className="mt-4 max-w-[46ch] text-[18px] leading-relaxed text-ink-2">{n.body}</p>
      <div className="mt-9 flex flex-wrap gap-3">
        <Button href={lh(locale)} size="lg">{n.home} <Arrow size={16} /></Button>
        <Button href={lh(locale, "/contact")} size="lg" variant="secondary">{n.contact}</Button>
      </div>
      <p className="mt-12 text-[15px] text-ink-3">{n.try}</p>
      <ul className="mt-3 flex flex-wrap gap-x-6 gap-y-3">
        {links.map(([href, label]) => <li key={href}><Link href={lh(locale, href)} className={`${linkCls} text-[16px] text-ink`}>{label}</Link></li>)}
      </ul>
    </Container>
  );
}
