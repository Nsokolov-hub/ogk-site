import type { Metadata } from 'next';
import { ArrowRight } from 'lucide-react';
import { getTranslations, setRequestLocale } from 'next-intl/server';
import type { Locale } from '@/i18n/routing';
import type { BreadcrumbItem } from '@/types/content';
import { PageHeader } from '@/components/content/PageHeader';
import { RequestBlock } from '@/components/content/RequestBlock';
import { breadcrumbsLd, JsonLd } from '@/components/seo/JsonLd';
import { Container } from '@/components/ui/Container';
import { Link } from '@/i18n/navigation';
import { getSiteSettings } from '@/lib/api';
import { getServices } from '@/lib/content-api';
import { pageMetadata, SITE_URL } from '@/lib/seo';

type Props = { params: Promise<{ locale: Locale }> };

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { locale } = await params;
  const t = await getTranslations({ locale, namespace: 'services.list' });
  return pageMetadata({ locale, path: '/services/', title: t('title'), description: t('description'), hasEn: true });
}

/** Список услуг (ТЗ 4.1): каждая строка — ссылка на страницу услуги с формой расчёта */
export default async function ServicesPage({ params }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations('services');
  const tc = await getTranslations('catalog');
  const [list, settings] = await Promise.all([getServices(locale), getSiteSettings(locale)]);
  const breadcrumbs: BreadcrumbItem[] = [{ label: tc('home'), href: '/' }, { label: t('list.breadcrumb') }];
  const ordered = [...list.filter((s) => s.slug === 'cold-chain'), ...list.filter((s) => s.slug !== 'cold-chain')];

  return (
    <>
      <JsonLd data={breadcrumbsLd(breadcrumbs, SITE_URL, locale, '/services/')} />
      <Container>
        <PageHeader breadcrumbs={breadcrumbs} title={t('list.h1')} lead={t('list.lead')} size="h1" />

        <ul className="mt-8 grid gap-3 md:grid-cols-2">
          {ordered.map((s) => (
            <li key={s.slug}>
              <Link
                href={`/services/${s.slug}/`}
                className="group flex h-full min-w-0 flex-col gap-3 rounded-card border border-border bg-surface p-5 transition-colors hover:border-accent/40 hover:bg-surface-strong"
              >
                <h2 className="text-h4 font-semibold text-text transition-colors group-hover:text-accent">{s.h1}</h2>
                <p className="flex-1 text-body text-text-secondary">{s.summary}</p>
                <span className="mt-auto inline-flex items-center gap-2 text-small font-semibold text-accent">
                  {s.form.title}
                  <ArrowRight aria-hidden size={18} strokeWidth={1.5} className="transition-transform group-hover:translate-x-1" />
                </span>
              </Link>
            </li>
          ))}
        </ul>

        <RequestBlock className="mt-8" title={t('list.requestTitle')} text={t('list.requestText')} docs={settings.docs} formType="services_request" />
      </Container>
    </>
  );
}
