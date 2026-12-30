import type { Metadata } from 'next';
import { getTranslations, setRequestLocale } from 'next-intl/server';
import type { Locale } from '@/i18n/routing';
import type { BreadcrumbItem } from '@/types/content';
import { PageHeader } from '@/components/content/PageHeader';
import { breadcrumbsLd, JsonLd } from '@/components/seo/JsonLd';
import { Container } from '@/components/ui/Container';
import { Link } from '@/i18n/navigation';
import { getSubstanceList } from '@/lib/product-api';
import { pageMetadata, SITE_URL } from '@/lib/seo';

type Props = { params: Promise<{ locale: Locale }> };

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { locale } = await params;
  const t = await getTranslations({ locale, namespace: 'substancePage.list' });
  return pageMetadata({ locale, path: '/substances/', title: t('title'), description: t('description'), hasEn: true });
}

/** Указатель субстанций А–Я: вход в страницы «стандарты и примеси к одному API» (ТЗ 4.1, SC-05) */
export default async function SubstancesIndex({ params }: Props) {
  const { locale } = await params;
  setRequestLocale(locale);
  const t = await getTranslations('substancePage.list');
  const tc = await getTranslations('catalog');
  const list = (await getSubstanceList(locale)).sort((a, b) => a.name.localeCompare(b.name, locale));
  const breadcrumbs: BreadcrumbItem[] = [{ label: tc('home'), href: '/' }, { label: t('breadcrumb') }];

  // Группы по первой букве названия на языке страницы
  const groups = new Map<string, typeof list>();
  for (const s of list) {
    const letter = s.name[0].toUpperCase();
    groups.set(letter, [...(groups.get(letter) ?? []), s]);
  }

  return (
    <>
      <JsonLd data={breadcrumbsLd(breadcrumbs, SITE_URL, locale, '/substances/')} />
      <Container>
        <PageHeader breadcrumbs={breadcrumbs} title={t('h1')} lead={t('lead')} />

        <nav aria-label={t('letters')} className="mt-7">
          <ul className="flex flex-wrap gap-2">
            {Array.from(groups.keys()).map((l) => (
              <li key={l}>
                <a href={`#letter-${l}`} className="inline-grid size-11 place-items-center rounded-field border border-border bg-surface text-body font-semibold text-text transition-colors hover:border-accent/40 hover:text-accent">
                  {l}
                </a>
              </li>
            ))}
          </ul>
        </nav>

        <div className="mt-8 columns-1 gap-5 md:columns-2 lg:columns-3">
          {Array.from(groups.entries()).map(([letter, items]) => (
            <section key={letter} id={`letter-${letter}`} aria-labelledby={`h-${letter}`} className="mb-4 break-inside-avoid scroll-mt-28 rounded-card border border-border bg-surface p-5">
              <h2 id={`h-${letter}`} className="text-h3 font-medium text-accent">
                {letter}
              </h2>
              <ul className="mt-3 flex flex-col divide-y divide-border">
                {items.map((s) => (
                  <li key={s.slug}>
                    <Link href={`/substances/${s.slug}/`} className="group flex min-h-11 items-center justify-between gap-3 rounded-sm py-2 text-body text-text transition-colors hover:text-accent">
                      <span className="chem-wrap min-w-0">
                        {s.name}
                      {locale === 'ru' ? <span className="text-small text-text-secondary group-hover:text-accent"> {s.nameEn}</span> : null}
                      </span>
                      <span className="shrink-0 text-small tabular-nums text-text-secondary">{s.count}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      </Container>
    </>
  );
}
