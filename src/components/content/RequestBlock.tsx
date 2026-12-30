import type { ReactNode } from 'react';
import type { SiteSettings } from '@/types/settings';
import { RequestForm } from '@/components/forms/RequestForm';
import { cn } from '@/lib/cn';

/** Блок заявки внизу страницы: заголовок и пояснение слева, форма справа */
export function RequestBlock({
  id = 'request',
  title,
  text,
  docs,
  defaultMessage,
  formType = 'request',
  aside,
  layout = 'split',
  className,
}: {
  id?: string;
  title: string;
  text: string;
  docs: SiteSettings['docs'];
  /** Подставленный запрос: товар, услуга, текст из поиска */
  defaultMessage?: string;
  formType?: string;
  aside?: ReactNode;
  layout?: 'split' | 'stack';
  className?: string;
}) {
  return (
    <section id={id} aria-labelledby={`${id}-title`} className={cn('min-w-0 scroll-mt-28 rounded-block border border-border bg-surface p-5 md:p-7', className)}>
      <div className={cn('grid gap-6', layout === 'split' && 'lg:grid-cols-[minmax(0,4fr)_minmax(0,7fr)] lg:gap-10')}>
        <div>
          <h2 id={`${id}-title`} className="text-h3 font-semibold text-text">
            {title}
          </h2>
          <p className="mt-2 text-body text-text-secondary">{text}</p>
          {aside}
        </div>
        <RequestForm docs={docs} defaultMessage={defaultMessage} formType={formType} />
      </div>
    </section>
  );
}
