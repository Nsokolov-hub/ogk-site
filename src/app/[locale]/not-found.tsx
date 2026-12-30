import { getLocale, getTranslations } from 'next-intl/server';
import type { Locale } from '@/i18n/routing';
import { HeaderSearch } from '@/components/layout/HeaderSearch';
import { Button } from '@/components/ui/Button';
import { Container } from '@/components/ui/Container';
import { getCatalogTree } from '@/lib/api';

/**
 * 404 (ТЗ SEO-05): объясняет, что случилось, и сразу даёт выход — поиск по кат. № и CAS,
 * разделы каталога, главную и заявку. Страница закрыта от индексации.
 */
export default async function NotFound() {
  const t = await getTranslations('notFound');
  const locale = (await getLocale()) as Locale;
  const tree = await getCatalogTree(locale);

  return (
    <Container className="pb-8 pt-24 lg:pt-28">
      {/* React 19 поднимает title и meta в head */}
      <title>{`${t('title')} — ОГК-ХИМ`}</title>
      <meta name="robots" content="noindex" />

      <div className="mx-auto min-w-0 max-w-[760px] rounded-block border border-border bg-surface p-5 md:p-8">
        <p className="font-mono text-body text-accent">{t('code')}</p>
        <h1 className="mt-3 text-h1 font-semibold text-text">{t('title')}</h1>
        <p className="mt-4 max-w-[60ch] text-lead text-text-secondary">{t('text')}</p>

        <div className="mt-6">
          <HeaderSearch />
        </div>

        <h2 className="mt-7 text-body font-semibold text-text">{t('sections')}</h2>
        <ul className="mt-3 flex flex-wrap gap-2">
          {tree.map((c) => (
            <li key={c.slug}>
              <Button href={c.href} variant="secondary" size="s" className="min-h-11 whitespace-normal">
                {c.short ?? c.name}
              </Button>
            </li>
          ))}
        </ul>

        <div className="mt-7 flex flex-wrap items-center gap-3">
          <Button href="/" size="m">
            {t('home')}
          </Button>
          <Button href="/rfq/" variant="secondary" size="m">
            {t('requestAction')}
          </Button>
        </div>
        <p className="mt-4 max-w-[60ch] text-small text-text-secondary">{t('request')}</p>
      </div>
    </Container>
  );
}
