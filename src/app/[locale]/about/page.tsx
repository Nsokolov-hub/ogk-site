import type { Metadata } from 'next';
import { ArrowRight } from 'lucide-react';
import { getTranslations, setRequestLocale } from 'next-intl/server';
import type { Locale } from '@/i18n/routing';
import type { BreadcrumbItem } from '@/types/content';
import { PageHeader } from '@/components/content/PageHeader';
import { RequestBlock } from '@/components/content/RequestBlock';
import { Requisites } from '@/components/content/Requisites';
import { breadcrumbsLd, JsonLd, organizationLd } from '@/components/seo/JsonLd';
import { Container } from '@/components/ui/Container';
import { Link } from '@/i18n/navigation';
import { getSiteSettings } from '@/lib/api';
import type { AboutPageContent } from '@/types/content';
import { previewParam } from '@/lib/content';
import { getTrustPage } from '@/lib/content-api';
import { ensurePage } from '@/lib/page-guard';
import { pageMetadata, SITE_URL } from '@/lib/seo';

type Props = { params: Promise<{ locale: Locale }>; searchParams: Promise<{ preview?: string }> };

export async function generateMetadata({ params, searchParams }: Props): Promise<Metadata> {
  const { locale } = await params;
  const page = ensurePage(await getTrustPage<AboutPageContent>('about', locale, previewParam((await searchParams).preview)), locale);
  return pageMetadata({ locale, path: '/about/', title: page.title, description: page.description, hasEn: page.hasEn });
}

/** О компании (ТЗ 10.4): чем занимаемся, как работаем, для кого, реквизиты */
export default async function AboutPage({ params, searchParams }: Props) {
  const { locale } = await params;
  const page = ensurePage(await getTrustPage<AboutPageContent>('about', locale, previewParam((await searchParams).preview)), locale);
  setRequestLocale(locale);
  const t = await getTranslations('trust');
  const tc = await getTranslations('catalog');
  const settings = await getSiteSettings(locale);
  const breadcrumbs: BreadcrumbItem[] = [{ label: tc('home'), href: '/' }, { label: page.h1 }];
  const h2 = 'text-h3 font-semibold text-text';

  return (
    <>
      <JsonLd data={[breadcrumbsLd(breadcrumbs, SITE_URL, locale, '/about/'), organizationLd(settings)]} />
      <Container>
        <PageHeader breadcrumbs={breadcrumbs} title={page.h1} lead={page.lead} size="h1" />

        {/* Подтверждённые цифры лендинга — крупно */}
        <dl className="mt-8 grid gap-3 sm:grid-cols-3">
          {page.facts.map((f) => (
            <div key={f.label} className="flex min-w-0 flex-col gap-2 rounded-card border border-border bg-surface p-5">
              <dt className="order-2 text-small text-text-secondary">{f.label}</dt>
              <dd className="text-h3 font-semibold text-accent">{f.value}</dd>
            </div>
          ))}
        </dl>

        <section aria-labelledby="about-requisites" className="mt-6 rounded-block border border-border bg-surface p-5 md:p-7">
          <div className="grid gap-5 lg:grid-cols-[minmax(0,4fr)_minmax(0,7fr)] lg:gap-8">
            <div>
              <h2 id="about-requisites" className={h2}>
                {t('requisites.title')}
              </h2>
              <ul className="mt-4 flex flex-wrap gap-2 text-small">
                <li>
                  <Link href="/contacts/" className="inline-flex min-h-11 items-center rounded-pill bg-accent px-4 font-semibold text-text-on-accent transition-colors hover:bg-accent-hover">
                    {t('links.contacts')}
                  </Link>
                </li>
                <li>
                  <Link href="/documents/" className="inline-flex min-h-11 items-center rounded-pill border border-border px-4 font-medium text-text transition-colors hover:border-accent/50 hover:text-accent">
                    {t('links.documents')}
                  </Link>
                </li>
                <li>
                  <Link href="/delivery/" className="inline-flex min-h-11 items-center rounded-pill border border-border px-4 font-medium text-text transition-colors hover:border-accent/50 hover:text-accent">
                    {t('links.delivery')}
                  </Link>
                </li>
              </ul>
            </div>
            <Requisites settings={settings} className="bg-base" />
          </div>
        </section>

        <div className="mt-14 flex flex-col gap-14 lg:mt-18 lg:gap-16">
          <section aria-labelledby="about-directions">
            <h2 id="about-directions" className={h2}>
              {t('about.directions')}
            </h2>
            <ul className="mt-5 grid gap-3 md:grid-cols-2">
              {page.directions.map((d) => (
                <li key={d.href}>
                  <Link href={d.href} className="group flex h-full flex-col gap-3 rounded-card border border-border bg-surface p-5 transition-colors hover:border-accent/40 hover:bg-surface-strong">
                    <span className="flex items-center justify-between gap-4 text-h4 font-medium text-text transition-colors group-hover:text-accent">
                      {d.title}
                      <ArrowRight aria-hidden size={20} strokeWidth={1.5} className="shrink-0 text-accent transition-transform group-hover:translate-x-1" />
                    </span>
                    <span className="text-body text-text-secondary">{d.text}</span>
                  </Link>
                </li>
              ))}
            </ul>
          </section>

          <section aria-labelledby="about-steps">
            <h2 id="about-steps" className={h2}>
              {t('about.steps')}
            </h2>
            <ol className="mt-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
              {page.steps.map((s, i) => (
                <li key={s.title} className="flex min-w-0 flex-col gap-3 rounded-card border border-border bg-surface p-5">
                  <span aria-hidden className="font-mono text-small font-semibold text-accent">
                    {i + 1}
                  </span>
                  <h3 className="text-h4 font-medium text-text">{s.title}</h3>
                  <p className="text-body text-text-secondary">{s.text}</p>
                </li>
              ))}
            </ol>
          </section>

          <section aria-labelledby="about-audience" className="grid gap-5 lg:grid-cols-[minmax(0,4fr)_minmax(0,7fr)] lg:gap-8">
            <h2 id="about-audience" className={h2}>
              {t('about.audience')}
            </h2>
            <ul className="grid gap-3 sm:grid-cols-2">
              {page.audience.map((a) => (
                <li key={a.title} className="rounded-card border border-border bg-surface p-5">
                  <h3 className="text-h4 font-medium text-text">{a.title}</h3>
                  <p className="mt-2 text-body text-text-secondary">{a.text}</p>
                </li>
              ))}
            </ul>
          </section>

          <RequestBlock title={t('requestTitle')} text={t('requestText')} docs={settings.docs} formType="about_request" />
        </div>
      </Container>
    </>
  );
}
