'use client';

import { useState, useEffect, useRef, useCallback, useId, type ReactNode } from 'react';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { Field } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import { Notice } from '@/components/ui/notice';
import { Spinner } from '@/components/ui/spinner';

// ============================================================
// PromptDialog - replaces window.prompt
// ============================================================

export function PromptDialog({
  open,
  title,
  description,
  placeholder,
  defaultValue = '',
  confirmLabel,
  cancelLabel,
  onConfirm,
  onCancel,
  validate,
}: {
  open: boolean;
  title: string;
  description?: string;
  placeholder?: string;
  defaultValue?: string;
  confirmLabel?: string;
  cancelLabel?: string;
  onConfirm: (value: string) => void;
  onCancel: () => void;
  validate?: (value: string) => string | null; // returns error message or null
}) {
  const t = useTranslations();
  const fieldId = useId();
  const [value, setValue] = useState(defaultValue);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) {
      setValue(defaultValue);
      setError(null);
      requestAnimationFrame(() => inputRef.current?.select());
    }
  }, [open, defaultValue]);

  const handleSubmit = useCallback(() => {
    const trimmed = value.trim();
    const err = !trimmed ? t('ui.dialogs.nameEmpty') : (validate?.(trimmed) ?? null);
    if (err) setError(err);
    else onConfirm(trimmed);
  }, [value, validate, onConfirm, t]);

  return (
    <Dialog
      open={open}
      title={title}
      description={description}
      onClose={onCancel}
      onSubmit={handleSubmit}
      footer={
        <>
          <Button variant="ghost" onClick={onCancel}>
            {cancelLabel ?? t('common.cancel')}
          </Button>
          <Button onClick={handleSubmit}>{confirmLabel ?? t('common.create')}</Button>
        </>
      }
    >
      <Field label={title} error={error} htmlFor={fieldId} className="[&>label]:sr-only">
        <Input
          id={fieldId}
          ref={inputRef}
          value={value}
          onChange={(e) => {
            setValue(e.target.value);
            setError(null);
          }}
          onKeyDown={(e) => {
            // ⌘/Ctrl+Enter is the dialog's own submit: answering here too would submit twice.
            if (e.key === 'Enter' && !e.metaKey && !e.ctrlKey) handleSubmit();
          }}
          placeholder={placeholder}
          aria-invalid={error ? true : undefined}
          className={cn(error && 'border-destructive')}
          data-autofocus
        />
      </Field>
    </Dialog>
  );
}

// ============================================================
// ConfirmDialog - replaces window.confirm
// ============================================================

/**
 * Asks before an action. With `confirmText`, the action stays disabled until that text is
 * typed (type-to-confirm, for what cannot be undone). `busy` and `error` let an async
 * action keep the dialog open while it runs and say why it failed.
 */
export function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel,
  cancelLabel,
  destructive = true,
  confirmText,
  busy = false,
  error,
  children,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  description?: ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  destructive?: boolean;
  confirmText?: string;
  busy?: boolean;
  error?: ReactNode;
  children?: ReactNode;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const t = useTranslations();
  const fieldId = useId();
  const [typed, setTyped] = useState('');
  useEffect(() => {
    if (open) setTyped('');
  }, [open]);
  const ready = !busy && (!confirmText || typed.trim() === confirmText);
  const confirm = () => {
    if (ready) onConfirm();
  };
  return (
    <Dialog
      open={open}
      size="sm"
      title={title}
      tone={destructive ? 'danger' : 'neutral'}
      onClose={onCancel}
      onSubmit={confirm}
      footer={
        <>
          <Button variant="ghost" onClick={onCancel}>
            {cancelLabel ?? t('common.cancel')}
          </Button>
          <Button variant={destructive ? 'destructive' : 'primary'} disabled={!ready} onClick={confirm}>
            {busy ? <Spinner size={14} /> : null}
            {confirmLabel ?? t('common.delete')}
          </Button>
        </>
      }
    >
      {description ? <p className="whitespace-pre-line break-words text-muted-foreground">{description}</p> : null}
      {children}
      {confirmText ? (
        <Field
          label={t.rich('ui.dialogs.typeToConfirm', {
            text: confirmText,
            code: (chunks) => <code className="font-mono">{chunks}</code>,
          })}
          htmlFor={fieldId}
        >
          <Input
            id={fieldId}
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.metaKey && !e.ctrlKey) confirm();
            }}
            autoComplete="off"
            spellCheck={false}
            data-autofocus
          />
        </Field>
      ) : null}
      {error ? <Notice tone="error">{error}</Notice> : null}
    </Dialog>
  );
}

// ============================================================
// usePrompt / useConfirm hooks for easy usage
// ============================================================

interface PromptState {
  open: boolean;
  title: string;
  description?: string;
  placeholder?: string;
  defaultValue: string;
  /** Unset: the dialog's own (Create). */
  confirmLabel?: string;
  resolve: ((value: string | null) => void) | null;
}

export function usePrompt() {
  const [state, setState] = useState<PromptState>({
    open: false,
    title: '',
    defaultValue: '',
    resolve: null,
  });

  const prompt = useCallback(
    (opts: {
      title: string;
      description?: string;
      placeholder?: string;
      defaultValue?: string;
      confirmLabel?: string;
    }): Promise<string | null> => {
      return new Promise((resolve) => {
        // A new question replaces a pending one: the pending one is answered "cancelled".
        setState((previous) => {
          previous.resolve?.(null);
          return {
          open: true,
          title: opts.title,
          description: opts.description,
          placeholder: opts.placeholder,
          defaultValue: opts.defaultValue || '',
          confirmLabel: opts.confirmLabel || undefined,
          resolve,
          };
        });
      });
    },
    []
  );

  const dialog = (
    <PromptDialog
      open={state.open}
      title={state.title}
      description={state.description}
      placeholder={state.placeholder}
      defaultValue={state.defaultValue}
      confirmLabel={state.confirmLabel}
      onConfirm={(value) => {
        state.resolve?.(value);
        setState((s) => ({ ...s, open: false, resolve: null }));
      }}
      onCancel={() => {
        state.resolve?.(null);
        setState((s) => ({ ...s, open: false, resolve: null }));
      }}
    />
  );

  return { prompt, dialog };
}

interface ConfirmState {
  open: boolean;
  title: string;
  description?: string;
  confirmText?: string;
  /** Unset: the dialog's own (Delete). */
  confirmLabel?: string;
  destructive: boolean;
  resolve: ((value: boolean) => void) | null;
}

export function useConfirm() {
  const [state, setState] = useState<ConfirmState>({
    open: false,
    title: '',
    destructive: true,
    resolve: null,
  });

  const confirm = useCallback(
    (opts: {
      title: string;
      description?: string;
      confirmLabel?: string;
      destructive?: boolean;
      /** Type-to-confirm: the text the person must type first. */
      confirmText?: string;
    }): Promise<boolean> => {
      return new Promise((resolve) => {
        setState((previous) => {
          previous.resolve?.(false);
          return {
          open: true,
          title: opts.title,
          description: opts.description,
          confirmLabel: opts.confirmLabel || undefined,
          destructive: opts.destructive ?? true,
          confirmText: opts.confirmText,
          resolve,
          };
        });
      });
    },
    []
  );

  const dialog = (
    <ConfirmDialog
      open={state.open}
      title={state.title}
      description={state.description}
      confirmLabel={state.confirmLabel}
      destructive={state.destructive}
      confirmText={state.confirmText}
      onConfirm={() => {
        state.resolve?.(true);
        setState((s) => ({ ...s, open: false, resolve: null }));
      }}
      onCancel={() => {
        state.resolve?.(false);
        setState((s) => ({ ...s, open: false, resolve: null }));
      }}
    />
  );

  return { confirm, dialog };
}
