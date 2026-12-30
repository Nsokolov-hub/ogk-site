import type { Metadata } from 'next';
import { CircleCheck } from 'lucide-react';
import { getTranslations, setRequestLocale } from 'next-intl/server';
import type { Locale } from '@/i18n/routing';
import type { BreadcrumbItem } from '@/types/content';
import { FaqSection } from '@/components/content/FaqSection';
import { LinkChips } from '@/components/content/LinkChips';
import { PageHeader } from '@/components/content/PageHeader';
import { RequestBlock } from '@/components/content/RequestBlock';
import { breadcrumbsLd, faqLd, JsonLd } from '@/components/seo/JsonLd';
import { Chip } from '@/components/ui/Chip';
import { Container } from '@/components/ui/Container';
import { getSiteSettings } from '@/lib/api';
import type { DeliveryPageContent } from '@/types/content';
import { previewParam } from '@/lib/content';
import { getTrustPage } from '@/lib/content-api';
import { ensurePage } from '@/lib/page-guard';
import { pageMetadata, SITE_URL } from '@/lib/seo';

type Props = { params: Promise<{ locale: Locale }>; searchParams: Promise<{ preview?: string }> };

export async function generateMetadata({ params, searchParams }: Props): Promise<Metadata> {
  const { locale } = await params;
  const page = ensurePage(await getTrustPage<DeliveryPageContent>('delivery', locale, previewParam((await searchParams).preview)), locale);
  return pageMetadata({ locale, path: '/delivery/', title: page.title, description: page.description, hasEn: page.hasEn });
}

/** Доставка и условия поставки (ТЗ 10.4): география, сроки, температура, оплата, документы */
export default async function DeliveryPage({ params, searchParams }: Props) {
  const { locale } = await params;
  const page = ensurePage(await getTrustPage<DeliveryPageContent>('delivery', locale, previewParam((await searchParams).preview)), locale);
  setRequestLocale(locale);
  const t = await getTranslations('trust');
  const tc = await getTranslations('catalog');
  const settings = await getSiteSettings(locale);
  const breadcrumbs: BreadcrumbItem[] = [{ label: tc('home'), href: '/' }, { label: page.h1 }];

  return (
    <>
      <JsonLd data={[breadcrumbsLd(breadcrumbs, SITE_URL, locale, '/delivery/'), faqLd(page.faq)]} />
      <Container>
        <PageHeader breadcrumbs={breadcrumbs} title={page.h1} lead={page.lead} size="h1" />

        {/* Оглавление-якоря: разделы длинной страницы условий */}
        <nav aria-label={t('delivery.toc')} className="mt-7">
          <ul className="flex flex-wrap gap-2">
            {page.sections.map((s) => (
              <li key={s.id}>
                <a href={`#${s.id}`} className="inline-flex min-h-11 items-center rounded-pill border border-border bg-surface px-4 text-small text-text transition-colors hover:border-accent/40 hover:text-accent">
                  {s.title}
                </a>
              </li>
            ))}
          </ul>
        </nav>

        <div className="mt-8 grid gap-3 md:grid-cols-2">
          {page.sections.map((s) => (
            <section
              key={s.id}
              id={s.id}
              aria-labelledby={`${s.id}-title`}
              className="min-w-0 scroll-mt-28 rounded-card border border-border bg-surface p-5"
            >
              <h2 id={`${s.id}-title`} className="text-h4 font-semibold text-text">
                {s.title}
              </h2>
              <div className="mt-3 flex min-w-0 flex-col gap-3">
                {s.text ? <p className="text-body text-text-secondary">{s.text}</p> : null}
                {s.items ? (
                  <ul className="flex flex-col gap-3">
                    {s.items.map((item) => (
                      <li key={item} className="flex gap-3 text-body text-text-secondary">
                        <CircleCheck aria-hidden size={22} strokeWidth={1.5} className="mt-0.5 shrink-0 text-accent" />
                        {item}
                      </li>
                    ))}
                  </ul>
                ) : null}
                {s.id === 'geo' ? (
                  <ul className="flex flex-wrap gap-2" aria-label={t('delivery.countries')}>
                    {page.countries.map((c) => (
                      <li key={c}>
                        <Chip label={c} />
                      </li>
                    ))}
                  </ul>
                ) : null}
              </div>
            </section>
          ))}
        </div>

        <div className="mt-12 flex flex-col gap-12 lg:gap-16">
          <FaqSection id="delivery-faq" title={t('faq')} items={page.faq} />
          <LinkChips id="delivery-links" title={t('related')} items={page.links} />
          <RequestBlock title={t('requestTitle')} text={t('requestText')} docs={settings.docs} formType="delivery_request" />
        </div>
      </Container>
    </>
  );
}
