import type { Metadata } from 'next';
import Image from 'next/image';
import { notFound } from 'next/navigation';
import { ArrowRight } from 'lucide-react';
import { getTranslations, setRequestLocale } from 'next-intl/server';
import type { Locale } from '@/i18n/routing';
import type { BreadcrumbItem } from '@/types/content';
import { CasLinks } from '@/components/content/CasLinks';
import { FaqSection } from '@/components/content/FaqSection';
import { LinkChips } from '@/components/content/LinkChips';
import { PageHeader } from '@/components/content/PageHeader';
import { RequestBlock } from '@/components/content/RequestBlock';
import { ProductCard } from '@/components/product/ProductCard';
import { breadcrumbsLd, faqLd, JsonLd } from '@/components/seo/JsonLd';
import { TrackView } from '@/components/seo/TrackView';
import { Button } from '@/components/ui/Button';
import { Container } from '@/components/ui/Container';
import { Link } from '@/i18n/navigation';
import { getCatalogTree, getSiteSettings } from '@/lib/api';
import { previewParam } from '@/lib/content';
import { getBrandPage, getBrands } from '@/lib/content-api';
import { pageMetadata, SITE_URL } from '@/lib/seo';

type Props = { params: Promise<{ locale: Locale; slug: string }>; searchParams: Promise<{ preview?: string }> };

export async function generateMetadata({ params, searchParams }: Props): Promise<Metadata> {
  const { locale, slug } = await params;
  const data = await getBrandPage(slug, locale, previewParam((await searchParams).preview));
  if (!data) return {};
  const b = data.brand;
  return pageMetadata({ locale, path: `/brands/${b.slug}/`, title: b.title, description: b.description, hasEn: b.hasEn });
}

export default async function BrandPage({ params, searchParams }: Props) {
  const { locale, slug } = await params;
  setRequestLocale(locale);
  const [data, brands, settings, tree] = await Promise.all([
    getBrandPage(slug, locale, previewParam((await searchParams).preview)),
    getBrands(locale),
    getSiteSettings(locale),
    getCatalogTree(locale),
  ]);
  if (!data) notFound();
  const t = await getTranslations('brands');
  const tc = await getTranslations('catalog');
  const b = data.brand;
  const path = `/brands/${b.slug}/`;

  const breadcrumbs: BreadcrumbItem[] = [
    { label: tc('home'), href: '/' },
    { label: t('list.breadcrumb'), href: '/brands/' },
    { label: b.name },
  ];
  const ld: Record<string, unknown>[] = [breadcrumbsLd(breadcrumbs, SITE_URL, locale, path)];
  if (b.faq?.length) ld.push(faqLd(b.faq));

  const facts = [
    ...(b.country ? [{ label: t('page.country'), value: b.country }] : []),
    { label: t('page.items'), value: data.count ? String(data.count) : t('page.onRequest') },
    { label: t('page.packaging'), value: b.customPackaging ? t('page.packagingCustom') : t('page.packagingFixed') },
  ];

  const otherBrands = brands.filter((x) => x.slug !== b.slug && x.wave === 1).map((x) => ({ label: x.name, href: `/brands/${x.slug}/` }));

  // Разделы с товарами бренда: из текста страницы, но без пустых (раздел могли убрать из каталога);
  // нет своих — самые большие разделы бренда по каталогу
  const countIn = (href: string) => data.categories.filter((c) => `/catalog/${c.slug}/`.startsWith(href)).reduce((n, c) => n + c.count, 0);
  const names = new Map(tree.flatMap((c) => [c, ...(c.children ?? [])]).map((c) => [c.href, c.name]));
  const written = b.groups.filter((g) => !g.href.startsWith('/catalog/') || !data.categories.length || countIn(g.href) > 0);
  const groups = written.length
    ? written
    : data.categories
        .map((c) => ({ label: names.get(`/catalog/${c.slug}/`) ?? '', href: `/catalog/${c.slug}/` }))
        .filter((g) => g.label)
        .slice(0, 8);
  const h2 = 'text-h3 font-semibold text-text';
  const allItems = (
    <Link
      href={`/catalog/?brand=${b.slug}`}
      className="inline-flex items-center gap-2 text-body font-medium text-accent transition-colors hover:text-accent-hover"
    >
      {t('page.allItems', { count: data.count })}
      <ArrowRight aria-hidden size={18} strokeWidth={1.5} />
    </Link>
  );

  return (
    <>
      <JsonLd data={ld} />
      <TrackView event="brand_view" params={{ brand: b.name }} />
      <Container>
        <PageHeader
          breadcrumbs={breadcrumbs}
          title={b.h1}
          lead={b.intro}
          aside={
            <div className="grid h-28 w-full place-items-center rounded-card border border-border bg-surface px-6 sm:w-64 lg:h-36">
              {b.logo ? (
                <Image src={b.logo} alt={t('page.logoAlt', { brand: b.name })} width={212} height={172} unoptimized priority className="h-20 w-auto object-contain lg:h-24" />
              ) : (
                <span className="text-h2 font-medium text-text">{b.name}</span>
              )}
            </div>
          }
        />

        <dl className="mt-7 grid gap-3 sm:grid-cols-3">
          {facts.map((f) => (
            <div key={f.label} className="min-w-0 rounded-field border border-border bg-surface p-4">
              <dt className="text-small text-text-secondary">{f.label}</dt>
              <dd className="mt-1 text-h4 font-semibold text-text">{f.value}</dd>
            </div>
          ))}
        </dl>

        <div className="mt-12 flex flex-col gap-12 lg:mt-16 lg:gap-16">
          {/* Разделы каталога с товарами бренда */}
          <section aria-labelledby="brand-groups">
            <h2 id="brand-groups" className={h2}>
              {t('page.groups', { brand: b.name })}
            </h2>
            <ul className="mt-6 flex flex-wrap gap-2">
              {groups.map((g) => {
                const count = countIn(g.href);
                return (
                  <li key={g.href}>
                    <Link
                      href={g.href}
                      className="inline-flex min-h-11 max-w-full flex-wrap items-center gap-x-2 rounded-field border border-border bg-surface px-4 py-2 text-body text-text transition-colors hover:border-accent/40 hover:text-accent"
                    >
                      {g.label}
                      {count ? <span className="text-small tabular-nums text-text-secondary">{count}</span> : null}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </section>

          {data.featuredProducts.length ? (
            <section aria-labelledby="brand-featured-products">
              <div className="flex flex-wrap items-end justify-between gap-4">
                <h2 id="brand-featured-products" className={h2}>
                  {t('page.featured', { brand: b.name })}
                </h2>
                {!data.products.length ? allItems : null}
              </div>
              <ul className="mt-5 grid gap-3 sm:grid-cols-2">
                {data.featuredProducts.map((product) => (
                  <li key={product.id}>
                    <Link
                      href={`/product/${product.slug}/`}
                      className="flex h-full flex-wrap items-baseline gap-x-2 rounded-field border border-border bg-surface p-4 text-body font-medium text-accent transition-colors hover:border-accent/40 hover:bg-surface-strong"
                    >
                      <span>{product.name}</span>
                      <span className="text-small text-text-secondary">{product.catalogNumber}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}

          {data.products.length ? (
            <section aria-labelledby="brand-products">
              <div className="flex flex-wrap items-end justify-between gap-4">
                <h2 id="brand-products" className={h2}>
                  {t('page.popular', { brand: b.name })}
                </h2>
                {allItems}
              </div>
              <ul className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {data.products.map((p) => (
                  <li key={p.id}>
                    <ProductCard product={p} size="sm" place="list" />
                  </li>
                ))}
              </ul>
            </section>
          ) : !data.featuredProducts.length ? (
            <section aria-labelledby="brand-products" className="rounded-block border border-border bg-surface p-5 md:p-7">
              <h2 id="brand-products" className={h2}>
                {t('page.noItemsTitle', { brand: b.name })}
              </h2>
              <p className="mt-3 max-w-[60ch] text-body text-text-secondary md:text-lg">{t('page.noItemsText')}</p>
              <Button href="#request" size="m" className="mt-6">
                {t('page.sendList')}
              </Button>
            </section>
          ) : null}

          {data.casPages.length ? (
            <section aria-labelledby="brand-substances">
              <div className="flex flex-wrap items-end justify-between gap-4">
                <h2 id="brand-substances" className={h2}>
                  {t('page.substances', { brand: b.name })}
                </h2>
                <Link href="/cas/" className="text-body font-medium text-accent transition-colors hover:text-accent-hover">
                  {t('page.substancesAll')}
                </Link>
              </div>
              <div className="mt-6">
                <CasLinks items={data.casPages} locale={locale} />
              </div>
            </section>
          ) : null}

          <section aria-labelledby="brand-about" className="max-w-[72ch]">
            <h2 id="brand-about" className={h2}>
              {t('page.about', { brand: b.name })}
            </h2>
            <div className="mt-6 flex flex-col gap-4 text-body text-text md:text-lg">
              {b.text.map((p) => (
                <p key={p.slice(0, 32)}>{p}</p>
              ))}
            </div>
          </section>

          {b.faq?.length ? <FaqSection id="brand-faq" title={t('page.faq')} items={b.faq} /> : null}

          <RequestBlock
            title={t('page.requestTitle', { brand: b.name })}
            text={t('page.requestText')}
            docs={settings.docs}
            formType="brand_request"
            defaultMessage={t('page.requestMessage', { brand: b.name })}
          />

          <LinkChips id="brand-others" title={t('page.others')} items={otherBrands} />
        </div>
      </Container>
    </>
  );
}
