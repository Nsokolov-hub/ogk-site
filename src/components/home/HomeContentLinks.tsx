import { ArrowRight, BookOpen, FlaskConical } from 'lucide-react';
import { getTranslations } from 'next-intl/server';
import type { Locale } from '@/i18n/routing';
import { getArticles, getSolutions } from '@/lib/content-api';
import { Container } from '@/components/ui/Container';
import { Button } from '@/components/ui/Button';
import { SectionHeading } from '@/components/ui/SectionHeading';
import { Link } from '@/i18n/navigation';

export async function HomeContentLinks({ locale }: { locale: Locale }) {
  const t = await getTranslations('home.directions');
  const [allArticles, allSolutions] = await Promise.all([
    getArticles(locale).catch(() => []),
    getSolutions(locale).catch(() => []),
  ]);
  const articles = allArticles.filter((item) => locale === 'ru' || item.hasEn).slice(0, 3);
  const solutions = allSolutions.filter((item) => locale === 'ru' || item.hasEn);
  return (
    <section aria-label={t('resources')}>
      <Container className="space-y-12">
        {solutions.length ? <div>
          <SectionHeading id="home-solutions" title={t('solutions')} />
          <ul className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">{solutions.map((item) => <li key={item.slug} className="flex"><Link href={`/solutions/${item.slug}/`} className="group flex w-full flex-col gap-3 rounded-card border border-border bg-surface p-5 hover:border-accent">
            <FlaskConical aria-hidden size={24} className="text-accent" /><span className="text-h4 font-semibold">{item.name}</span><span className="text-small leading-relaxed text-text-secondary">{item.summary}</span><ArrowRight aria-hidden size={18} className="mt-auto text-accent" />
          </Link></li>)}</ul>
          <Button href="/solutions/" variant="secondary" className="mt-4">{t('allSolutions')}</Button>
        </div> : null}
        {articles.length ? <div>
          <SectionHeading id="home-articles" title={t('articles')} />
          <ul className="grid gap-3 md:grid-cols-3">{articles.map((item) => <li key={item.slug} className="flex"><Link href={`/articles/${item.slug}/`} className="group flex w-full flex-col gap-3 rounded-card border border-border bg-surface p-5 hover:border-accent">
            <BookOpen aria-hidden size={22} className="text-accent" /><span className="font-semibold">{item.h1}</span><span className="line-clamp-3 text-small leading-relaxed text-text-secondary">{item.lead}</span><ArrowRight aria-hidden size={18} className="mt-auto text-accent" />
          </Link></li>)}</ul>
          <Button href="/articles/" variant="secondary" className="mt-4">{t('allArticles')}</Button>
        </div> : null}
      </Container>
    </section>
  );
}
