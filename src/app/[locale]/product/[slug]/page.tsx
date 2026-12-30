import type { Metadata } from 'next';
import type { ReactNode } from 'react';
import { notFound } from 'next/navigation';
import { ArrowRight, TriangleAlert } from 'lucide-react';
import { getTranslations, setRequestLocale } from 'next-intl/server';
import { fillTemplate, getSite } from '@/lib/content';
import type { Locale } from '@/i18n/routing';
import type { BreadcrumbItem } from '@/types/content';
import { ProductTable } from '@/components/catalog/ProductTable';
import { facetValueLabel } from '@/components/catalog/facet-label';
import { FaqSection } from '@/components/content/FaqSection';
import { Formula } from '@/components/content/Formula';
import { RequestBlock } from '@/components/content/RequestBlock';
import { Breadcrumbs } from '@/components/layout/Breadcrumbs';
import { AvailabilityBadge } from '@/components/product/AvailabilityBadge';
import { ProductCard } from '@/components/product/ProductCard';
import { ProductImage } from '@/components/product/ProductImage';
import { CopyButton } from '@/components/product/detail/CopyButton';
import { DocumentList } from '@/components/product/detail/DocumentList';
import { ProductIdentityNote } from '@/components/product/detail/ProductIdentityNote';
import { ProductOrderPanel } from '@/components/product/detail/ProductOrderPanel';
import { ProductStickyBar } from '@/components/product/detail/ProductStickyBar';
import { ProductTabs } from '@/components/product/detail/ProductTabs';
import { breadcrumbsLd, faqLd, JsonLd, productLd } from '@/components/seo/JsonLd';
import { TrackView } from '@/components/seo/TrackView';
import { Container } from '@/components/ui/Container';
import { Link, permanentRedirect } from '@/i18n/navigation';
import { getSiteSettings } from '@/lib/api';
import { cn } from '@/lib/cn';
import { getProductPage, toPreview, type ProductPageData } from '@/lib/product-api';
import { absoluteUrl, pageMetadata, SITE_URL } from '@/lib/seo';

type Props = { params: Promise<{ locale: Locale; slug: string }> };

/** Название в Title — не длиннее ~70 знаков, по границе слова */
function shortName(name: string, max = 70) {
  if (name.length <= max) return name;
  const cut = name.slice(0, max);
  return `${cut.slice(0, cut.lastIndexOf(' ')).replace(/[,;(]+$/, '')}…`;
}

const COLD = new Set(['2-8', '-20', '-80']);

/** Русское название длиннее — в Title не ставим: каталожный номер и CAS должны остаться в начале заголовка */
const RU_NAME_IN_TITLE = 40;

/**
 * Русское название позиции (аудит 11.11.2026): в Яндексе вещество ищут и по-русски, а название производителя
 * латинское. Берём название самой карточки, иначе — страницы вещества по CAS; у стандарта субстанции — МНН.
 * Примеси и метаболиты по МНН не называем: «Atorvastatin impurity A (аторвастатин)» читалось бы как перевод.
 */
function russianName(data: ProductPageData, locale: Locale): string | null {
  if (locale !== 'ru') return null;
  const { product: p, substance, casPage } = data;
  const own = p.nameRu ?? casPage?.nameRu ?? (substance && p.substance?.role === 'api' ? substance.name.toLowerCase() : null);
  return own && own.toLowerCase() !== p.name.toLowerCase() ? own : null;
}

/** Метатеги по шаблону ТЗ 10.2 */
export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { locale, slug } = await params;
  const data = await getProductPage(slug, locale);
  if (!data || 'moved' in data) return {};
  const [t, site] = await Promise.all([getTranslations({ locale, namespace: 'productPage.meta' }), getSite()]);
  const p = data.product;
  const manufacturer = p.identity?.manufacturer ?? p.brand.name;
  const numberLabel = p.cardType === 'equipment' ? 'P/N' : t('number');
  const ids = [`${p.brand.name}`, `${numberLabel} ${p.catalogNumber}`, p.cas ? `CAS ${p.cas}` : null, p.formula ? p.formula : null]
    .filter(Boolean)
    .join(', ');
  const logistics = p.storage && COLD.has(p.storage) ? t('cold') : t('ambient');
  // Порядок (SEO-02): ручные Title и Description карточки → шаблон из админки → шаблон ТЗ 10.2 из messages
  const own = p.seo?.[locale];
  const template = site.metaTemplates?.product?.[locale] ?? {};
  const ru = russianName(data, locale);
  const withRu = (name: string, max = Infinity) => (ru && ru.length <= max ? `${name} (${ru})` : name);
  const values = { name: withRu(shortName(p.name, ru ? 60 : 70), RU_NAME_IN_TITLE), brand: manufacturer, number: p.catalogNumber, cas: p.cas, ids, logistics, numberLabel };
  const titleTemplate = p.cas ? template.title : (template.titleNoCas ?? template.title);
  const title =
    own?.title ||
    (titleTemplate
      ? fillTemplate(titleTemplate, values)
      : p.cas
        ? t('title', { name: values.name, brand: manufacturer, number: p.catalogNumber, cas: p.cas })
        : t('titleNoCas', { name: values.name, brand: manufacturer, number: p.catalogNumber, numberLabel }));
  const description =
    own?.description ||
    (template.description
      ? fillTemplate(template.description, { ...values, name: withRu(shortName(p.name, 90)) })
      : t('description', { name: withRu(shortName(p.name, 90)), ids, logistics }));

  return pageMetadata({ locale, path: `/product/${p.identity?.canonicalSlug ?? p.slug}/`, title, description,
    index: p.indexable, hasEn: p.hasEn });
}

export default async function ProductPage({ params }: Props) {
  const { locale, slug } = await params;
  setRequestLocale(locale);
  const [data, settings] = await Promise.all([getProductPage(slug, locale), getSiteSettings(locale)]);
  if (!data) notFound();
  // URL-03: адрес сменился — 301 на текущий
  if ('moved' in data) return permanentRedirect({ href: `/product/${data.moved}/`, locale });

  const t = await getTranslations('productPage');
  const tc = await getTranslations('catalog');
  const { product: p, categories, substance } = data;
  const ruName = russianName(data, locale);
  const preview = toPreview(p);
  const path = `/product/${p.slug}/`;

  const breadcrumbs: BreadcrumbItem[] = [
    { label: tc('home'), href: '/' },
    { label: tc('catalog'), href: '/catalog/' },
    ...categories.map((c) => ({ label: c.name, href: c.href })),
    { label: p.name },
  ];

  const numberLabel =
    p.cardType === 'equipment' ? t('ids.partNumber') : t('ids.catalogNumber');
  const strainCode = p.attributes?.strain_code?.join(', ');
  const productLabel = `${p.name}, ${p.brand.name} ${p.catalogNumber}`;
  // Что это за позиция, если нет русского названия: роль по субстанции или раздел каталога
  const deepest = categories.at(-1);
  const brandNamedSub = categories.length === 2 && categories[0].slug === 'reference-standards' && deepest?.slug !== 'impurity-standards';
  const kindLabel =
    substance && p.substance
      ? `${t(`roles.${p.substance.role}`)}: ${substance.name.toLowerCase()}`
      : (brandNamedSub ? categories[0].name : deepest?.name) ?? '';
  const ld: Record<string, unknown>[] = [
    breadcrumbsLd(breadcrumbs, SITE_URL, locale, path),
    productLd({
      url: absoluteUrl(locale, `/product/${p.identity?.canonicalSlug ?? p.slug}/`),
      name: p.name,
      alternateName: ruName ?? undefined,
      sku: p.catalogNumber,
      brand: p.identity?.manufacturer ?? p.brand.name,
      description: p.description[0],
      image: p.image ? `${SITE_URL}${p.image.src}` : undefined,
      cas: p.cas,
      category: categories.at(-1)?.name,
    }),
  ];
  if (p.faq?.length) ld.push(faqLd(p.faq));

  // Ключевые идентификаторы в панели заказа (ТЗ 5.4); пустые не выводим
  const ids: { label: string; value: ReactNode; copy?: string }[] = [
    { label: numberLabel, value: p.catalogNumber, copy: p.catalogNumber },
    ...(strainCode ? [{ label: t('ids.strainCode'), value: strainCode, copy: strainCode }] : []),
    ...(p.cas ? [{ label: t('ids.cas'), value: p.cas, copy: p.cas }] : []),
    ...(p.formula ? [{ label: t('ids.formula'), value: <Formula value={p.formula} /> }] : []),
    ...(p.molecularWeight ? [{ label: t('ids.mw'), value: t('ids.mwValue', { value: p.molecularWeight }) }] : []),
    ...(p.purity ? [{ label: t('ids.purity'), value: p.purity }] : []),
    ...(p.storage ? [{ label: t('ids.storage'), value: facetValueLabel(tc, 'storage', { value: p.storage, label: p.storage }) }] : []),
  ];

  // Технические данные: все заполненные поля типа карточки (ТЗ 5.2)
  const specs: { label: string; value: ReactNode }[] = [
    { label: t('ids.brand'), value: p.identity?.manufacturer ?? p.brand.name },
    { label: numberLabel, value: p.catalogNumber },
    ...(strainCode ? [{ label: t('ids.strainCode'), value: strainCode }] : []),
    ...(p.cas ? [{ label: t('ids.cas'), value: p.cas }] : []),
    ...(p.altCas?.length ? [{ label: t('ids.altCas'), value: p.altCas.join(', ') }] : []),
    ...(p.formula ? [{ label: t('ids.formula'), value: <Formula value={p.formula} /> }] : []),
    ...(p.molecularWeight ? [{ label: t('ids.mw'), value: t('ids.mwValue', { value: p.molecularWeight }) }] : []),
    ...(p.iupacName ? [{ label: t('ids.iupac'), value: <span className="chem-wrap">{p.iupacName}</span> }] : []),
    ...(p.synonyms?.length ? [{ label: t('ids.synonyms'), value: p.synonyms.join('; ') }] : []),
    ...(p.purity ? [{ label: t('ids.purity'), value: p.purity }] : []),
    ...(p.monograph ? [{ label: t('ids.monograph'), value: p.monograph }] : []),
    ...(substance && p.substance
      ? [
          {
            label: t('ids.substance'),
            value: (
              <Link href={`/substances/${substance.slug}/`} className="text-accent underline-offset-2 hover:underline">
                {substance.name} — {tc(`values.type.${p.substance.role}`).toLowerCase()}
              </Link>
            ),
          },
        ]
      : []),
    ...(p.attributes?.purpose?.length
      ? [{ label: t('ids.purpose'), value: p.attributes.purpose.map((v) => facetValueLabel(tc, 'purpose', { value: v, label: v })).join(', ') }]
      : []),
    // Параметры колонки ВЭЖХ из значений фильтров — у импортированных карточек, где своих характеристик нет:
    // по ним закупщик сверяет позицию с методикой (у описанных карточек они уже в p.specs)
    ...(['phase', 'length', 'diameter', 'particle', 'ph'] as const)
      .filter((key) => !p.specs?.length && p.attributes?.[key]?.length)
      .map((key) => ({ label: tc(`facets.${key}`), value: (p.attributes?.[key] ?? []).join(', ') })),
    ...(p.specs ?? []),
    ...(p.packagings.length ? [{ label: t('ids.packagings'), value: p.packagings.map((x) => x.label).join(', ') }] : []),
    ...(p.customPackaging ? [{ label: t('ids.customPackaging'), value: t('ids.customPackagingValue') }] : []),
    ...(p.storage ? [{ label: t('ids.storage'), value: facetValueLabel(tc, 'storage', { value: p.storage, label: p.storage }) }] : []),
    ...(p.shipping ? [{ label: t('ids.shipping'), value: t(`shipping.${p.shipping}`) }] : []),
    ...(p.dangerousGoods ? [{ label: t('ids.dangerous'), value: t('ids.yes') }] : []),
  ];

  const description = (
    <div className="grid items-start gap-4 sm:grid-cols-[minmax(0,150px)_minmax(0,1fr)] lg:grid-cols-[minmax(0,180px)_minmax(0,1fr)] lg:gap-5">
      <ProductImage product={preview} sizes="180px" priority note className="mx-auto w-full max-w-[180px]" />
      <div className="flex min-w-0 max-w-[72ch] flex-col gap-4 text-body leading-relaxed text-text-secondary">
        {p.description.map((para) => (
          <p key={para.slice(0, 32)}>{para}</p>
        ))}
      </div>
    </div>
  );
  const specsTable = (
    <dl className="overflow-hidden rounded-field border border-border">
      {specs.map((row, i) => (
        <div
          key={`${row.label}-${i}`}
          className={cn('grid gap-1 border-b border-border px-4 py-3 last:border-0 sm:grid-cols-[minmax(0,2fr)_minmax(0,3fr)] sm:gap-4', i % 2 === 0 ? 'bg-surface' : 'bg-base')}
        >
          <dt className="text-small text-text-secondary sm:text-body">{row.label}</dt>
          <dd className="chem-wrap min-w-0 text-body tabular-nums text-text">{row.value}</dd>
        </div>
      ))}
    </dl>
  );

  const h2 = 'text-h3 font-semibold text-text';
  const isChemical = p.cardType === 'standard';

  return (
    <>
      <JsonLd data={ld} />
      <TrackView event="product_view" params={{ sku: p.catalogNumber, brand: p.brand.name, category: p.categorySlug }} demandSlug={p.slug} />
      <Container className="pt-24 lg:pt-28">
        <Breadcrumbs items={breadcrumbs} className="[&_li:last-child]:min-w-0 [&_li:last-child>span]:line-clamp-1" />

        {/* Название, подтверждённый производитель и тип позиции — первый экран карточки. */}
        <div className="mt-4 max-w-[960px]">
          <div className="mb-2 flex flex-wrap items-center gap-3">
            {p.brand.page ? (
              <Link href={`/brands/${p.brand.slug}/`} className="text-small font-medium text-accent transition-colors hover:text-accent-hover">{p.brand.name}</Link>
            ) : <span className="text-small font-medium text-accent">{p.brand.name}</span>}
            <AvailabilityBadge availability={p.availability} place="label" />
          </div>
          <h1 className="chem-wrap text-title font-semibold text-text">{p.name}</h1>
          <p className="mt-3 text-lead text-text-secondary">{p.nameRu ?? data.casPage?.nameRu ?? kindLabel}</p>
        </div>

        <ProductIdentityNote identity={p.identity} slug={p.slug} locale={locale} />

        {p.discontinued ? (
          <p role="note" className="mt-6 flex max-w-[880px] gap-3 rounded-field bg-warning/10 p-4 text-body text-text">
            <TriangleAlert aria-hidden size={22} strokeWidth={1.5} className="shrink-0 text-warning" />
            <span>
              <strong className="font-medium">{t('discontinued')}.</strong> {t('discontinuedText')}
            </span>
          </p>
        ) : null}

        <div className="mt-6 grid items-start gap-5 lg:grid-cols-[minmax(0,7fr)_minmax(0,4fr)] lg:gap-6">
          <div className="min-w-0 space-y-5">
            <section aria-label={t('tabs.label')} className="min-w-0">
              <ProductTabs
                label={t('tabs.label')}
                tabs={[
                  { id: 'description', label: t('tabs.description'), content: description },
                  { id: 'specs', label: t('tabs.specs'), content: specsTable },
                  {
                    id: 'documents', label: t('docs.title'), content: <DocumentList documents={p.documents} productLabel={productLabel} sku={p.catalogNumber} withBatchCoa={isChemical} />,
                  },
                ]}
              />
            </section>
          </div>

          {/* Правый рабочий блок: идентификаторы, фасовка, количество и коммерческие действия. */}
          <aside className="min-w-0 rounded-card border border-border bg-surface p-4 md:p-5">
            <dl className="grid gap-1 text-small">
              {ids.map((row) => (
                <div key={row.label} className="grid min-w-0 grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)] items-center gap-2 border-b border-border pb-1 last:border-0">
                  <dt className="text-text-secondary">{row.label}</dt>
                  <dd className="flex min-w-0 items-center justify-end gap-1 text-right text-text">
                    <span id={row.copy ? `copy-${row.copy}` : undefined} className={cn('chem-wrap min-w-0', row.copy && 'font-mono tabular-nums')}>{row.value}</span>
                    {row.copy ? <CopyButton value={row.copy} label={row.label} /> : null}
                  </dd>
                </div>
              ))}
            </dl>
            {p.customPackaging ? <p className="mt-3 text-small text-accent">{t('anyPackaging')}</p> : null}
            <div id="product-order" className="mt-4 scroll-mt-24">
              <ProductOrderPanel product={preview} phone={settings.phone} className="rounded-none bg-transparent p-0 md:p-0" />
            </div>
            {p.brand.page ? <Link href={`/brands/${p.brand.slug}/`} className="mt-5 inline-flex items-center gap-1.5 text-small font-medium text-accent hover:text-accent-hover">{p.brand.name}<ArrowRight aria-hidden size={16} strokeWidth={1.5} /></Link> : null}
          </aside>
        </div>

        <div className="mt-12 flex flex-col gap-14 lg:gap-20">
          {substance && data.sameSubstance.length ? (
            <section aria-labelledby="product-substance">
              <div className="flex flex-wrap items-end justify-between gap-4">
                <h2 id="product-substance" className={h2}>
                  {t('sections.substance', { name: substance.name })}
                </h2>
                <Link
                  href={`/substances/${substance.slug}/`}
                  className="inline-flex items-center gap-2 text-body font-medium text-accent transition-colors hover:text-accent-hover"
                >
                  {t('sections.substanceAll', { count: data.sameSubstanceTotal + 1 })}
                  <ArrowRight aria-hidden size={18} strokeWidth={1.5} />
                </Link>
              </div>
              <div className="mt-6">
                <ProductTable items={data.sameSubstance} caption={t('sections.substance', { name: substance.name })} />
              </div>
            </section>
          ) : null}

          {data.analogues.length ? (
            <section aria-labelledby="product-analogues">
              <div className="flex flex-wrap items-end justify-between gap-4">
                <h2 id="product-analogues" className={h2}>
                  {t('sections.analogues')}
                </h2>
                {data.casPage ? (
                  <Link
                    href={`/cas/${data.casPage.cas}/`}
                    className="inline-flex items-center gap-2 text-body font-medium text-accent transition-colors hover:text-accent-hover"
                  >
                    {t('sections.casAll', { name: data.casPage.name, count: data.casPage.offers })}
                    <ArrowRight aria-hidden size={18} strokeWidth={1.5} />
                  </Link>
                ) : null}
              </div>
              <ul className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {data.analogues.map((a) => (
                  <li key={a.id}>
                    <ProductCard product={a} size="sm" place="card" />
                  </li>
                ))}
              </ul>
            </section>
          ) : null}

          {data.accessories.length ? (
            <section aria-labelledby="product-accessories">
              <h2 id="product-accessories" className={h2}>
                {t('sections.accessories')}
              </h2>
              <ul className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {data.accessories.map((a) => (
                  <li key={a.id}>
                    <ProductCard product={a} size="sm" place="card" />
                  </li>
                ))}
              </ul>
            </section>
          ) : null}

          {p.faq?.length ? <FaqSection id="product-faq" title={t('sections.faq')} items={p.faq} /> : null}

          <RequestBlock
            id="product-request"
            title={t('sections.requestTitle')}
            text={t('sections.requestText')}
            docs={settings.docs}
            formType="product_request"
            defaultMessage={t('sections.requestMessage', { product: productLabel, cas: p.cas ? `, CAS ${p.cas}` : '' })}
          />
        </div>
      </Container>
      <ProductStickyBar product={preview} phone={settings.phone} />
    </>
  );
}

