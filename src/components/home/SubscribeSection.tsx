import type { HomeContent } from '@/types/content';
import type { SiteSettings } from '@/types/settings';
import { SubscribeForm } from '@/components/forms/SubscribeForm';
import { Container } from '@/components/ui/Container';

/** Сбор e-mail (Feedback): блок со свечением и формой подписки */
export function SubscribeSection({ subscribe, docs }: { subscribe: HomeContent['subscribe']; docs: SiteSettings['docs'] }) {
  return (
    <section aria-labelledby="subscribe-title" className="mt-24 md:mt-32 lg:mt-40">
      <Container>
        <div className="grid gap-6 rounded-block border border-border bg-surface p-5 md:p-8 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)] lg:items-center lg:gap-8">
          <div>
            <h2 id="subscribe-title" className="text-h2 font-medium text-text">
              {subscribe.title} <span className="text-accent">{subscribe.accent}</span>
            </h2>
            <p className="mt-3 text-lead text-text-secondary">{subscribe.text}</p>
          </div>
          <SubscribeForm docs={docs} />
        </div>
      </Container>
    </section>
  );
}
