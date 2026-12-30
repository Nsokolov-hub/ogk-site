import type { Metadata } from 'next';
import Image from 'next/image';
import { ArrowUpRight } from 'lucide-react';
import { getTranslations, setRequestLocale } from 'next-intl/server';
import type { Locale } from '@/i18n/routing';
import type { BreadcrumbItem } from '@/types/content';
import { PageHeader } from '@/components/content/PageHeader';
import { RequestBlock } from '@/components/content/RequestBlock';
import { breadcrumbsLd, JsonLd } from '@/components/seo/JsonLd';
import { Container } from '@/components/ui/Container';
import { Link } from '@/i18n/navigation';
import { getSiteSettings } from '@/lib/api';
import { getBrands } from '@/lib/content-api';
import { pageMetadata, SITE_URL } from '@/lib/seo';

type Props = { params: Promise<{ locale: Locale }> };

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { locale } = await params;
  const t = await getTranslations({ locale, namespace: 'brands.list' });
  return pageMetadata({ locale, path: '/brands/', title: t('title'), description: t('description'), hasEn: true });
}

/** Все производители (ТЗ 4.1): плитка бренда ведёт на его страницу */
export default async function BrandsPage({ params }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations('brands');
  const tc = await getTranslations('catalog');
  const [brands, settings] = await Promise.all([getBrands(locale), getSiteSettings(locale)]);
  const breadcrumbs: BreadcrumbItem[] = [{ label: tc('home'), href: '/' }, { label: t('list.breadcrumb') }];
  const sorted = [...brands].sort((a, b) => a.wave - b.wave || b.count - a.count);

  return (
    <>
      <JsonLd data={breadcrumbsLd(breadcrumbs, SITE_URL, locale, '/brands/')} />
      <Container>
        <PageHeader breadcrumbs={breadcrumbs} title={t('list.h1')} lead={t('list.lead')} size="h1" />

        <ul className="mt-8 grid gap-3 md:grid-cols-2 lg:grid-cols-3">
          {sorted.map((b) => (
            <li key={b.slug}>
              <Link
                href={`/brands/${b.slug}/`}
                className="group flex h-full min-w-0 flex-col gap-3 rounded-card border border-border bg-surface p-5 transition-colors hover:border-accent/40 hover:bg-surface-strong"
              >
                <span className="flex min-w-0 items-center justify-between gap-3">
                  <span className="flex min-w-0 flex-col gap-1">
                    {b.country ? <span className="text-caption font-medium text-accent">{b.country}</span> : null}
                    <span className="chem-wrap text-h4 font-semibold text-text transition-colors group-hover:text-accent">{b.name}</span>
                  </span>
                  {b.logo ? (
                    <span className="grid h-12 w-20 shrink-0 place-items-center rounded-sm bg-base-deep p-1.5">
                      <Image src={b.logo} alt="" width={212} height={172} unoptimized className="max-h-9 w-full object-contain" />
                    </span>
                  ) : (
                    <ArrowUpRight aria-hidden size={18} strokeWidth={1.5} className="shrink-0 text-text-secondary transition-colors group-hover:text-accent" />
                  )}
                </span>
                <span className="chem-wrap flex-1 text-body text-text-secondary">{b.summary}</span>
                <span className="mt-auto flex items-center justify-between gap-2 pt-1 text-small text-text-secondary">
                  {b.count ? t('list.count', { count: b.count }) : t('list.onRequest')}
                  {b.logo ? <ArrowUpRight aria-hidden size={16} strokeWidth={1.5} className="shrink-0 transition-colors group-hover:text-accent" /> : null}
                </span>
              </Link>
            </li>
          ))}
        </ul>

        <RequestBlock className="mt-12" title={t('list.requestTitle')} text={t('list.requestText')} docs={settings.docs} formType="brands_request" />
      </Container>
    </>
  );
}
