import Image from 'next/image';
import { ArrowRight, FlaskConical, ClipboardList, Truck } from 'lucide-react';
import { getTranslations } from 'next-intl/server';
import type { Category } from '@/types/catalog';
import type { HeroSlide } from '@/types/content';
import { Container } from '@/components/ui/Container';
import { Button } from '@/components/ui/Button';
import { SectionHeading } from '@/components/ui/SectionHeading';
import { Link } from '@/i18n/navigation';

const directionImages: Partial<Record<HeroSlide['plate'], string>> = {
  chromatography: '/images/redesign/chromatography.webp',
  logistics: '/images/redesign/pharma-transport.webp',
};

export async function HomeDirections({ categories, slides }: { categories: Category[]; slides: HeroSlide[] }) {
  const t = await getTranslations('home.directions');
  return (
    <section aria-labelledby="directions-title">
      <Container>
        <SectionHeading id="directions-title" title={t('title')} subtitle={t('subtitle')} />
        <div className="grid gap-3 md:grid-cols-2">
          {slides.map((slide) => {
            const image = directionImages[slide.plate];
            return (
              <article key={slide.id} className="grid overflow-hidden rounded-block border border-border bg-surface sm:grid-cols-[minmax(0,1fr)_36%] md:grid-cols-1 lg:grid-cols-[minmax(0,1fr)_38%]">
                <div className="flex min-w-0 flex-col items-start p-5 sm:p-6">
                  <h3 className="text-h3 font-semibold">{slide.title}</h3>
                  <p className="mt-2 text-small leading-relaxed text-text-secondary">{slide.subtitle}</p>
                  <div className="mt-auto flex flex-wrap gap-2 pt-5">{slide.ctas.map((cta) => <Button key={cta.href} href={cta.href} variant={cta.variant} size="s">{cta.label}</Button>)}</div>
                </div>
                {image ? <div className="relative min-h-[150px] sm:min-h-[190px]"><Image src={image} alt="" fill sizes="(max-width: 767px) 100vw, 35vw" className="object-cover" /></div> : null}
              </article>
            );
          })}
        </div>
        <div className="mt-4 grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
          {categories.map((category) => <Link href={category.href} key={category.slug} className="group flex min-w-0 flex-col justify-between gap-3 rounded-card border border-border bg-surface p-3.5 hover:border-accent sm:p-4">
            <FlaskConical aria-hidden size={20} className="text-accent" />
            <span className="min-w-0 text-small font-semibold group-hover:text-accent">{category.name}</span>
            <ArrowRight aria-hidden size={16} className="text-text-secondary group-hover:text-accent" />
          </Link>)}
        </div>
      </Container>
    </section>
  );
}

export async function RequestSteps() {
  const t = await getTranslations('home.directions');
  const steps = [
    { key: 'find', icon: FlaskConical },
    { key: 'quote', icon: ClipboardList },
    { key: 'supply', icon: Truck },
  ] as const;
  return (
    <section id="how-request" aria-labelledby="how-title">
      <Container>
        <div className="rounded-block border border-border bg-surface p-5 sm:p-8">
          <SectionHeading id="how-title" title={t('howTitle')} subtitle={t('howLead')} />
          <ol className="grid gap-3 sm:grid-cols-3">{steps.map(({ key, icon: Icon }) => <li key={key} className="rounded-card border border-border bg-base p-4">
            <Icon aria-hidden size={24} className="mb-4 text-accent" /><h3 className="font-semibold">{t(`${key}Title`)}</h3><p className="mt-2 text-small leading-relaxed text-text-secondary">{t(`${key}Text`)}</p>
          </li>)}</ol>
          <Button href="/rfq/" className="mt-5" icon={<ArrowRight aria-hidden size={18} />}>{t('send')}</Button>
        </div>
      </Container>
    </section>
  );
}
