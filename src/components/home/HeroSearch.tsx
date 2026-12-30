'use client';

import { useRef, useState } from 'react';
import { ArrowRight, FileSpreadsheet, ListChecks, Search } from 'lucide-react';
import { useTranslations } from 'next-intl';
import type { Category } from '@/types/catalog';
import type { HomeContent } from '@/types/content';
import { Button } from '@/components/ui/Button';
import { SearchBox } from '@/components/search/SearchBox';
import { Container } from '@/components/ui/Container';
import { Link } from '@/i18n/navigation';

/** Основной вход в коммерческий сценарий: точный поиск либо готовый список позиций. */
export function HeroSearch({ search, intro, categories }: { search: HomeContent['hero']['search']; intro?: HomeContent['hero']['slides'][number]; categories: Category[] }) {
  const t = useTranslations('home.heroSearch');
  const th = useTranslations('home.hero');
  const [query, setQuery] = useState('');
  const ref = useRef<HTMLElement>(null);

  function tryExample(value: string) {
    setQuery(value);
    ref.current?.querySelector<HTMLInputElement>('input[type="search"]')?.focus();
  }

  return (
    <section ref={ref} aria-label={th('region')} className="home-hero relative pt-28 sm:pt-32">
      <Container>
        <div className="mx-auto max-w-[780px] text-center">
          <h1 className="text-h1 font-semibold tracking-tight text-text">{intro?.title || t('title')}</h1>
          {intro?.subtitle ? <p className="mt-3 text-lead font-medium text-text-secondary">{intro.subtitle}</p> : null}
          <p className="mx-auto mt-3 max-w-[630px] text-body leading-relaxed text-text-secondary sm:text-lead">{t('lead')}</p>
          <div className="mt-6 flex flex-wrap items-center justify-center gap-2 sm:mt-7 sm:gap-3">
            {intro?.ctas.length ? intro.ctas.map((action) => <Button key={action.href} href={action.href} variant={action.variant}>{action.label}</Button>) : <Button href="/catalog/">{t('openCatalog')}</Button>}
            <Button href="#how-request" variant="secondary">{t('howRequest')}</Button>
          </div>
        </div>
        <div className="relative z-10 mt-8 grid rounded-block border border-border bg-surface shadow-[0_12px_42px_rgb(0_0_0/0.18)] md:mt-10 md:grid-cols-[200px_minmax(0,1fr)]">
          <nav aria-label={t('sections')} className="hidden border-r border-border p-4 md:block">
            <p className="mb-3 text-caption font-medium text-text-secondary">{t('sections')}</p>
            <ul className="space-y-1">
              {categories.map((category) => <li key={category.slug}><Link href={category.href} className="flex items-center justify-between gap-2 rounded-sm px-2 py-2.5 text-small text-text-secondary transition-colors hover:bg-surface-strong hover:text-accent"><span>{category.short || category.name}</span><ArrowRight aria-hidden size={14} className="shrink-0" /></Link></li>)}
            </ul>
          </nav>
          <div className="min-w-0 p-4 sm:p-5 md:p-6">
            <h2 className="text-h4 font-semibold">{t('searchTitle')}</h2>
            <p className="mt-1 text-small text-text-secondary">{search.title}</p>
            <SearchBox size="lg" value={query} onValueChange={setQuery} requestHref="/rfq/#file" place="hero" className="mt-4" />
            {search.examples.length ? <div className="mt-3 flex flex-wrap items-center gap-1.5 text-caption">
              <span className="mr-1 text-text-secondary">{t('examples')}</span>
              {search.examples.map((example) => <button key={example} type="button" aria-label={t('exampleLabel', { q: example })} onClick={() => tryExample(example)} className="min-h-9 rounded-pill border border-border bg-base px-3 font-mono hover:border-accent hover:text-accent">{example}</button>)}
            </div> : null}
            <div className="mt-5 grid gap-2.5 sm:grid-cols-3">
              {[
                { href: '/catalog/', icon: Search, title: t('singleTitle'), text: t('singleText') },
                { href: '/rfq/#bulk', icon: ListChecks, title: t('parseList'), text: t('listText') },
                { href: '/rfq/#file', icon: FileSpreadsheet, title: t('listAction'), text: t('fileText') },
              ].map(({ href, icon: Icon, title, text }) => <Link key={href} href={href} className="group flex min-w-0 flex-col gap-2 rounded-card border border-border bg-base p-3.5 hover:border-accent sm:p-4">
                <Icon aria-hidden size={20} className="text-accent" />
                <span className="font-semibold text-small group-hover:text-accent">{title}</span>
                <span className="text-caption leading-relaxed text-text-secondary">{text}</span>
              </Link>)}
            </div>
          </div>
        </div>
      </Container>
    </section>
  );
}
