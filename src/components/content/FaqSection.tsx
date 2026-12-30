import { ChevronDown } from 'lucide-react';
import type { Faq } from '@/types/content';
import { cn } from '@/lib/cn';

/**
 * Частые вопросы: нативные details/summary — работают без JS, ответы есть в HTML.
 * Разметка FAQPage ставится только там, где этот блок виден (SEO-06).
 */
export function FaqSection({ id, title, items, className }: { id: string; title: string; items: Faq[]; className?: string }) {
  if (!items.length) return null;
  return (
    <section aria-labelledby={id} className={cn('max-w-[960px]', className)}>
      <h2 id={id} className="text-h3 font-semibold text-text">
        {title}
      </h2>
      <div className="mt-4 flex flex-col gap-2">
        {items.map((f) => (
          <details key={f.q} className="group rounded-field border border-border bg-surface px-4 transition-colors open:border-accent/40 md:px-5">
            <summary className="flex min-h-12 cursor-pointer list-none items-center justify-between gap-4 py-3.5 text-body font-semibold text-text [&::-webkit-details-marker]:hidden">
              {f.q}
              <ChevronDown aria-hidden size={20} strokeWidth={1.5} className="shrink-0 text-accent transition-transform group-open:rotate-180" />
            </summary>
            <p className="pb-4 text-body leading-relaxed text-text-secondary">{f.a}</p>
          </details>
        ))}
      </div>
    </section>
  );
}
