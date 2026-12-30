import { getTranslations } from 'next-intl/server';
import type { HomeContent } from '@/types/content';
import type { SiteSettings } from '@/types/settings';
import { RequestForm } from '@/components/forms/RequestForm';
import { ArrowRight } from 'lucide-react';
import { Icon } from '@/components/ui/Icon';
import { Container } from '@/components/ui/Container';
import { SectionHeading } from '@/components/ui/SectionHeading';
import { Link } from '@/i18n/navigation';

/** «Отправьте ваш запрос»: четыре обещания лендинга + форма */
export async function RequestSection({ request, docs }: { request: HomeContent['request']; docs: SiteSettings['docs'] }) {
  const t = await getTranslations('home.request');
  return (
    <section id="request" aria-labelledby="request-title" className="mt-24 md:mt-32 lg:mt-40">
      <Container>
        <SectionHeading id="request-title" title={request.title} accent={request.accent} />
        <div className="grid gap-4 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)] lg:gap-6">
          <div className="order-2 rounded-block border border-border bg-surface p-5 lg:order-1 lg:p-7">
            <ul className="flex flex-col gap-5 lg:gap-6">
              {request.promises.map((p) => (
                <li key={p.id} className="flex items-start gap-5 lg:gap-8">
                  <span className="grid size-11 shrink-0 place-items-center rounded-card bg-surface-strong text-accent"><Icon name={p.icon} /></span>
                  <div>
                    <span className="block font-semibold text-text">{p.title}</span>
                    <span className="mt-2 block text-small leading-relaxed text-text-secondary">{p.text}</span>
                  </div>
                </li>
              ))}
            </ul>
            <Link
              href="/contacts/"
              className="mt-6 inline-flex items-center gap-2 text-small font-semibold text-accent hover:underline"
            >
              {t('toContacts')} <ArrowRight aria-hidden size={20} />
            </Link>
          </div>
          <div className="order-1 min-w-0 rounded-block border border-border bg-surface p-4 sm:p-6 lg:order-2">
            <RequestForm docs={docs} />
          </div>
        </div>
      </Container>
    </section>
  );
}
