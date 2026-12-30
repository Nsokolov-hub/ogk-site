import type { Metadata } from 'next';
import { notFound } from 'next/navigation';
import { getTranslations, setRequestLocale } from 'next-intl/server';
import { fillTemplate, getSite, previewParam } from '@/lib/content';
import type { Locale } from '@/i18n/routing';
import type { BreadcrumbItem } from '@/types/content';
import { Formula } from '@/components/content/Formula';
import { PageHeader } from '@/components/content/PageHeader';
import { RequestBlock } from '@/components/content/RequestBlock';
import { SubstancePicker } from '@/components/product/SubstancePicker';
import { breadcrumbsLd, JsonLd } from '@/components/seo/JsonLd';
import { Container } from '@/components/ui/Container';
import { permanentRedirect } from '@/i18n/navigation';
import { getSiteSettings } from '@/lib/api';
import { getSubstancePage } from '@/lib/product-api';
import { pageMetadata, SITE_URL } from '@/lib/seo';

type Props = { params: Promise<{ locale: Locale; slug: string }>; searchParams: Promise<{ preview?: string }> };

/** Метатеги по шаблону ТЗ 10.2; index — при ≥ 3 позициях и тексте (ТЗ 4.1) */
export async function generateMetadata({ params, searchParams }: Props): Promise<Metadata> {
  const { locale, slug } = await params;
  const data = await getSubstancePage(slug, locale, previewParam((await searchParams).preview));
  if (!data || 'moved' in data) return {};
  const [t, site] = await Promise.all([getTranslations({ locale, namespace: 'substancePage.meta' }), getSite()]);
  const s = data.substance;
  const impurities = data.items.filter((p) => p.substance?.role !== 'api').length;
  const brands = data.brands.slice(0, 4).join(', ');
  // Шаблон из админки (SEO-02), иначе шаблон ТЗ 10.2 из messages
  const template = site.metaTemplates?.substance?.[locale] ?? {};
  return pageMetadata({
    locale,
    path: `/substances/${s.slug}/`,
    title: template.title ? fillTemplate(template.title, { name: s.name }) : t('title', { name: s.name }),
    description: template.description
      ? fillTemplate(template.description, { name: s.name, count: impurities, brands })
      : t('description', { name: s.name, count: impurities, brands }),
    index: data.indexable,
    hasEn: s.hasEn,
  });
}

export default async function SubstancePage({ params, searchParams }: Props) {
  const { locale, slug } = await params;
  setRequestLocale(locale);
  const [data, settings] = await Promise.all([getSubstancePage(slug, locale, previewParam((await searchParams).preview)), getSiteSettings(locale)]);
  if (!data) notFound();
  if ('moved' in data) return permanentRedirect({ href: `/substances/${data.moved}/`, locale });
  const t = await getTranslations('substancePage');
  const tc = await getTranslations('catalog');
  const s = data.substance;
  const path = `/substances/${s.slug}/`;

  const breadcrumbs: BreadcrumbItem[] = [
    { label: tc('home'), href: '/' },
    { label: t('list.breadcrumb'), href: '/substances/' },
    { label: s.name },
  ];

  const facts = [
    { label: t('facts.inn'), value: s.nameEn },
    ...(s.cas ? [{ label: 'CAS', value: s.cas }] : []),
    ...(s.formula ? [{ label: t('facts.formula'), value: <Formula value={s.formula} /> }] : []),
    ...(s.molecularWeight ? [{ label: t('facts.mw'), value: t('facts.mwValue', { value: s.molecularWeight }) }] : []),
    { label: t('facts.items'), value: String(data.items.length) },
    { label: t('facts.brands'), value: data.brands.join(', ') },
  ];

  return (
    <>
      <JsonLd data={breadcrumbsLd(breadcrumbs, SITE_URL, locale, path)} />
      <Container>
        <PageHeader breadcrumbs={breadcrumbs} title={t('h1', { name: s.name })} lead={s.description?.[0]} />

        <dl className="mt-7 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {facts.map((f) => (
            <div key={f.label} className="min-w-0 rounded-field border border-border bg-surface p-4">
              <dt className="text-small text-text-secondary">{f.label}</dt>
              <dd className="chem-wrap mt-1 text-body font-semibold tabular-nums text-text md:text-h4">{f.value}</dd>
            </div>
          ))}
        </dl>

        <div className="mt-10 lg:mt-12">
          <SubstancePicker
            groups={data.groups.map((g) => ({ role: g.role, title: t(`groups.${g.role}`), items: g.items }))}
          />
        </div>

        {s.description && s.description.length > 1 ? (
          <section aria-labelledby="substance-about" className="mt-12 max-w-[72ch] lg:mt-16">
            <h2 id="substance-about" className="text-h3 font-medium text-text">
              {t('about', { name: s.name })}
            </h2>
            <div className="mt-6 flex flex-col gap-4 text-body text-text md:text-lg">
              {s.description.slice(1).map((p) => (
                <p key={p.slice(0, 32)}>{p}</p>
              ))}
              {s.synonyms?.length ? (
                <p className="text-body text-text-secondary">
                  {t('synonyms')}: {s.synonyms.join('; ')}
                </p>
              ) : null}
            </div>
          </section>
        ) : null}

        <RequestBlock
          className="mt-12 lg:mt-16"
          title={t('requestTitle', { name: s.name })}
          text={t('requestText')}
          docs={settings.docs}
          formType="substance_request"
          defaultMessage={t('requestMessage', { name: s.name, cas: s.cas ?? '' })}
        />
      </Container>
    </>
  );
}
