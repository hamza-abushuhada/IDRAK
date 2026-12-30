import type { Metadata } from "next";
import { getCopy, resolveLocale } from "@/components/marketing/copy";
import { pageMeta } from "@/components/marketing/meta";
import { Container, Kicker } from "@/components/marketing/primitives";
import { ContactForm } from "@/components/marketing/Forms";

type P = { params: Promise<{ locale: string }> };

export async function generateMetadata({ params }: P): Promise<Metadata> {
  return pageMeta(await resolveLocale(params), "contact", "/contact");
}

export default async function ContactPage({ params }: P) {
  const C = getCopy(await resolveLocale(params)).contact;
  return (
    <Container className="grid grid-cols-1 gap-14 pb-24 pt-12 sm:pt-16 lg:grid-cols-12 lg:gap-16">
      <div className="lg:col-span-5">
        <Kicker tone="terra" className="mb-5">{C.kicker}</Kicker>
        <h1 className="font-serif text-[40px] font-[380] leading-[1.04] tracking-[-0.022em] text-ink text-balance sm:text-[56px] rtl:font-semibold rtl:leading-[1.35] rtl:tracking-normal">{C.title}</h1>
        <p className="mt-6 max-w-[40ch] text-[17px] leading-[1.65] text-ink-2">{C.sub}</p>
        <div className="mt-10 border-t border-ink/80 pt-6">
          <h2 className="text-[16px] font-medium text-ink">{C.asideTitle}</h2>
          <ul className="mt-3 space-y-2">
            {C.aside.map((x) => (
              <li key={x} className="flex gap-3 text-[16px] leading-relaxed text-ink-2"><span aria-hidden className="mt-[13px] h-px w-3.5 shrink-0 bg-terra" /> {x}</li>
            ))}
          </ul>
          <p className="mt-8 text-[15px] text-ink-2"><span className="text-ink-3">{C.placeLabel}: </span>{C.place}</p>
        </div>
      </div>
      <div className="lg:col-span-7">
        <div className="rounded-[18px] border border-line bg-paper-2 p-6 sm:p-10">
          <ContactForm />
        </div>
      </div>
    </Container>
  );
}
