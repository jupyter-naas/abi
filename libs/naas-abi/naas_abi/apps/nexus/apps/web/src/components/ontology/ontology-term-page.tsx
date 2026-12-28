'use client';

/**
 * A term's page, separate from an ontology's detail. The URL is the route
 * (`view=term&term=&termType=`): opening it directly shows this page. The back
 * control names the ontology tab the person left (`from`), or All Ontologies.
 */
import { useRouter, useSearchParams } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { ArrowLeft, X } from 'lucide-react';
import { useText } from '@/i18n/message';
import { OntologyDictionaryEntry } from '@/components/shell/sidebar/ontology-dictionary-entry';
import { dashboardRoute } from '@/lib/ontology-dashboard';
import { termPageReturnLabel, termPageReturnRoute } from '@/lib/ontology-page';
import '@/components/access/policies/policies.css';
import './ontology-page.css';

export function OntologyTermPage() {
  const tc = useTranslations('common');
  const text = useText();
  const router = useRouter();
  const query = useSearchParams()?.toString() || '';
  const label = text(termPageReturnLabel(query));
  const back = () => router.push(`?${termPageReturnRoute(query)}`, { scroll: false });
  const close = () => {
    const next = dashboardRoute(query);
    next.delete('from');
    router.push(`?${next}`, { scroll: false });
  };
  return (
    <div className="ontology-page ontology-page--detail">
      <div className="ontology-detail-chrome">
        <div className="ontology-detail-toolbar">
          <button type="button" className="access-policy-back shrink-0" data-action="back" onClick={back}>
            <ArrowLeft size={14} aria-hidden /> {label}
          </button>
          <button type="button" className="ontology-page-close shrink-0" aria-label={tc('close')} onClick={close}>
            <X size={18} aria-hidden />
          </button>
        </div>
      </div>
      <main className="ontology-page-body ontology-page-body--detail">
        <div className="ontology-page-entry">
          <OntologyDictionaryEntry layout="page" showBack={false} />
        </div>
      </main>
    </div>
  );
}
