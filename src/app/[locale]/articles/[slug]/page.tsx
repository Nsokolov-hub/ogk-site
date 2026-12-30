import type { Metadata } from 'next';
import { BadgeCheck } from 'lucide-react';
import { getFormatter, getTranslations, setRequestLocale } from 'next-intl/server';
import type { Locale } from '@/i18n/routing';
import type { BreadcrumbItem } from '@/types/content';
import { ArticleBody } from '@/components/content/ArticleBody';
import { LinkChips } from '@/components/content/LinkChips';
import { Breadcrumbs } from '@/components/layout/Breadcrumbs';
import { articleLd, breadcrumbsLd, JsonLd } from '@/components/seo/JsonLd';
import { Button } from '@/components/ui/Button';
import { Container } from '@/components/ui/Container';
import { Link } from '@/i18n/navigation';
import { previewParam } from '@/lib/content';
import { getArticle, getArticles, getAuthor } from '@/lib/content-api';
import { ensurePage, previewMetadata } from '@/lib/page-guard';
import { absoluteUrl, pageMetadata, SITE_URL } from '@/lib/seo';

type Props = { params: Promise<{ locale: Locale; slug: string }>; searchParams: Promise<{ preview?: string }> };

export async function generateMetadata({ params, searchParams }: Props): Promise<Metadata> {
  const { locale, slug } = await params;
  const found = await getArticle(slug, locale, previewParam((await searchParams).preview));
  const a = found.page;
  if (!a) return {};
  const author = (await getAuthor(a.authorSlug)).page;
  return previewMetadata(pageMetadata({
    locale,
    path: `/articles/${a.slug}/`,
    title: a.title,
    description: a.description,
    hasEn: a.hasEn,
    ogType: 'article',
    article: { publishedTime: a.publishedAt, modifiedTime: a.updatedAt, authors: author ? [author.name] : [] },
  }), found.preview);
}

/** Статья (ТЗ 10.4): автор, даты публикации и обновления, оглавление, ссылки на каталог и услуги, спокойный CTA */
export default async function ArticlePage({ params, searchParams }: Props) {
  const { locale, slug } = await params;
  setRequestLocale(locale);
  const a = ensurePage(await getArticle(slug, locale, previewParam((await searchParams).preview)), locale);
  const [authorResult, all] = await Promise.all([getAuthor(a.authorSlug), getArticles(locale)]);
  const author = authorResult.page;
  const t = await getTranslations('articles');
  const tc = await getTranslations('catalog');
  const format = await getFormatter();
  const date = (d: string) => format.dateTime(new Date(d), { day: 'numeric', month: 'long', year: 'numeric' });
  const path = `/articles/${a.slug}/`;
  const authorPath = author ? `/authors/${author.slug}/` : undefined;

  const breadcrumbs: BreadcrumbItem[] = [
    { label: tc('home'), href: '/' },
    { label: t('list.breadcrumb'), href: '/articles/' },
    { label: a.h1 },
  ];
  const toc = a.body.filter((b): b is Extract<typeof b, { type: 'h2' }> => b.type === 'h2');
  const more = all.filter((x) => x.slug !== a.slug).slice(0, 2);

  return (
    <>
      <JsonLd
        data={[
          breadcrumbsLd(breadcrumbs, SITE_URL, locale, path),
          articleLd({
            url: absoluteUrl(locale, path),
            headline: a.h1,
            description: a.description,
            datePublished: a.publishedAt,
            dateModified: a.updatedAt,
            author: { name: author?.name ?? 'ОГК-ХИМ', url: authorPath ? absoluteUrl(locale, authorPath) : `${SITE_URL}/`, jobTitle: author?.role },
            siteUrl: SITE_URL,
          }),
        ]}
      />
      <Container className="pt-24 lg:pt-28">
        <Breadcrumbs items={breadcrumbs} />

        <header className="mt-4 max-w-[880px]">
          <h1 className="text-h1 font-semibold text-text">{a.h1}</h1>
          <p className="mt-3 max-w-[68ch] text-lead text-text-secondary">{a.lead}</p>
          <div className="mt-5 flex flex-wrap items-center gap-x-5 gap-y-2 border-y border-border py-3 text-small text-text-secondary">
            {author ? (
              <p>
                {t('author')}:{' '}
                <Link href={authorPath!} className="text-text underline-offset-2 hover:text-accent hover:underline">
                  {author.name}
                </Link>
              </p>
            ) : null}
            <p>
              {t('published')} <time dateTime={a.publishedAt}>{date(a.publishedAt)}</time>
            </p>
            {a.updatedAt !== a.publishedAt ? (
              <p>
                {t('updated')} <time dateTime={a.updatedAt}>{date(a.updatedAt)}</time>
              </p>
            ) : null}
            <p>{t('readingTime', { minutes: a.readingMinutes })}</p>
            {a.reviewed ? (
              <p className="inline-flex items-center gap-1.5 text-accent">
                <BadgeCheck aria-hidden size={18} strokeWidth={1.5} />
                {t('reviewed')}
              </p>
            ) : null}
          </div>
        </header>

        <div className="mt-8 grid gap-7 lg:grid-cols-[minmax(0,3fr)_minmax(0,8fr)] lg:gap-10">
          {/* Оглавление: на десктопе прилипает слева */}
          <nav aria-label={t('toc')} className="rounded-card border border-border bg-surface p-4 lg:sticky lg:top-24 lg:self-start">
            <p className="text-body font-medium text-text">{t('toc')}</p>
            <ol className="mt-3 flex flex-col gap-1">
              {toc.map((h) => (
                <li key={h.id}>
                  <a href={`#${h.id}`} className="block rounded-sm px-2 py-2 text-small text-text-secondary transition-colors hover:bg-surface-strong hover:text-accent">
                    {h.text}
                  </a>
                </li>
              ))}
            </ol>
          </nav>

          <div className="min-w-0 max-w-[72ch]">
            <ArticleBody blocks={a.body} />

            <LinkChips id="article-links" title={t('links')} items={a.links} className="mt-16" />

            {/* Спокойный CTA в конце статьи */}
            <aside aria-labelledby="article-cta" className="mt-10 rounded-block border border-border bg-surface p-5 md:p-7">
              <h2 id="article-cta" className="text-h3 font-medium text-text">
                {a.cta.title}
              </h2>
              <p className="mt-3 text-body text-text-secondary md:text-lg">{a.cta.text}</p>
              <Button href={a.cta.href} size="m" className="mt-6">
                {a.cta.label}
              </Button>
            </aside>

            {author ? (
              <section aria-labelledby="article-author" className="mt-16 flex items-center gap-5">
                <span aria-hidden className="grid size-16 shrink-0 place-items-center rounded-full bg-surface-strong text-h4 font-medium text-accent">
                  {author.name
                    .split(' ')
                    .slice(0, 2)
                    .map((w) => w[0])
                    .join('')}
                </span>
                <div>
                  <h2 id="article-author" className="text-body font-medium text-text">
                    <Link href={authorPath!} className="transition-colors hover:text-accent">
                      {author.name}
                    </Link>
                  </h2>
                  <p className="text-small text-text-secondary">{author.role}</p>
                </div>
              </section>
            ) : null}
          </div>
        </div>

        {more.length ? (
          <section aria-labelledby="more-articles" className="mt-12 lg:mt-16">
            <h2 id="more-articles" className="text-h3 font-medium text-text">
              {t('more')}
            </h2>
            <ul className="mt-6 grid gap-4 md:grid-cols-2 md:gap-6">
              {more.map((m) => (
                <li key={m.slug}>
                  <Link href={`/articles/${m.slug}/`} className="group flex h-full flex-col gap-3 rounded-card border border-border bg-surface p-5 transition-colors hover:border-accent/40 hover:bg-surface-strong">
                    <span className="text-h4 font-medium text-text transition-colors group-hover:text-accent">{m.h1}</span>
                    <span className="text-body text-text-secondary">{m.lead}</span>
                  </Link>
                </li>
              ))}
            </ul>
          </section>
        ) : null}
      </Container>
    </>
  );
}
