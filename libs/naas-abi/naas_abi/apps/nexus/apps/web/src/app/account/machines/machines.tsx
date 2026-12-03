'use client';

import { useCallback, useEffect, useState } from 'react';
import { Plus } from 'lucide-react';
import {
  EnrolCode,
  Machine,
  MachinesError,
  createEnrolCode,
  enrolCommands,
  listMachines,
  removeMachine,
  timeLeft,
} from '@/lib/machines';
import { AccountPageHeader } from '../components/account-page-header';
import { AccountSectionCard } from '../components/account-section-card';
import { CodePanel, MachinesTable } from './machines-view';
import '../api-keys/api-keys.css';
import './machines.css';

// While a code is shown, the list is read again this often: the new machine
// appears when it enrols, and the online state follows the heartbeats.
const REFRESH_MS = 5000;

function messageOf(error: unknown, fallback: string): string {
  return error instanceof MachinesError || error instanceof Error ? error.message : fallback;
}

export default function MachinesPage() {
  const [machines, setMachines] = useState<Machine[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  // The code just made: in memory until dismissed, never in storage.
  const [code, setCode] = useState<EnrolCode | null>(null);
  const [making, setMaking] = useState(false);
  const [codeError, setCodeError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [now, setNow] = useState(() => Date.now());
  const [confirmingId, setConfirmingId] = useState<string | null>(null);
  const [removingId, setRemovingId] = useState<string | null>(null);
  const [removeError, setRemoveError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      setMachines(await listMachines());
    } catch (error) {
      setLoadError(messageOf(error, 'Could not load your machines.'));
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (!code) return;
    const tick = setInterval(() => setNow(Date.now()), 1000);
    const refresh = setInterval(() => void load(), REFRESH_MS);
    return () => {
      clearInterval(tick);
      clearInterval(refresh);
    };
  }, [code, load]);

  const handleMakeCode = async () => {
    setCodeError(null);
    setMaking(true);
    try {
      setCode(await createEnrolCode());
      setCopied(false);
      setNow(Date.now());
    } catch (error) {
      setCodeError(messageOf(error, 'Could not make an enrol code.'));
    } finally {
      setMaking(false);
    }
  };

  const handleCopy = async () => {
    if (!code) return;
    try {
      await navigator.clipboard.writeText(enrolCommands(code.code, code.api_url).join('\n'));
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  };

  const handleRemove = async (id: string) => {
    setRemoveError(null);
    setRemovingId(id);
    try {
      await removeMachine(id);
      setMachines((current) => (current ?? []).filter((machine) => machine.id !== id));
      setConfirmingId(null);
    } catch (error) {
      setRemoveError(messageOf(error, 'Could not remove the machine.'));
    } finally {
      setRemovingId(null);
    }
  };

  return (
    <div className="account-api-keys-page">
      <AccountPageHeader
        title="Machines"
        subtitle="Your computers that run agent sessions with abi-node"
        actions={
          <button
            onClick={() => void handleMakeCode()}
            disabled={making}
            className="account-api-keys-create-button"
          >
            <Plus size={16} />
            Add a machine
          </button>
        }
      />

      {codeError && (
        <p role="alert" className="account-api-keys-error">
          {codeError}
        </p>
      )}

      {code && (
        <CodePanel
          code={code}
          left={timeLeft(code.expires_at, now)}
          copied={copied}
          onCopy={() => void handleCopy()}
          onDismiss={() => setCode(null)}
        />
      )}

      {removeError && (
        <p role="alert" className="account-api-keys-error">
          {removeError}
        </p>
      )}

      <AccountSectionCard flush overflowHidden>
        {loadError ? (
          <div className="account-api-keys-empty">
            <p role="alert" className="account-api-keys-error">
              {loadError}
            </p>
            <button onClick={() => void load()} className="account-api-keys-create-form-cancel">
              Try again
            </button>
          </div>
        ) : machines === null ? (
          <div className="account-api-keys-empty" aria-busy="true">
            <p className="account-api-keys-empty-text">Loading your machines…</p>
          </div>
        ) : (
          <MachinesTable
            machines={machines}
            confirmingId={confirmingId}
            removingId={removingId}
            onAskRemove={setConfirmingId}
            onCancelRemove={() => setConfirmingId(null)}
            onRemove={(id) => void handleRemove(id)}
            now={now}
          />
        )}
      </AccountSectionCard>

      <div className="account-api-keys-usage">
        <h3 className="account-api-keys-usage-title">About machines</h3>
        <p className="account-api-keys-usage-description">
          A machine runs your agent sessions on your own computer, in a sandbox. It has its own
          key, which reaches only that machine&apos;s messages. Remove a machine and its key stops
          working at once.
        </p>
      </div>
    </div>
  );
}
