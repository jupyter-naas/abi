'use client';

import { AlertTriangle } from 'lucide-react';
import { AccountPageHeader } from '../components/account-page-header';
import './security.css';

// No API lists or revokes a person's own sessions, and none deletes their own
// account: Log out (top right) ends this session, and a platform administrator
// deletes accounts from Settings › Users. The page says so rather than offer
// buttons that do nothing.
export default function SecurityPage() {
  return (
    <div className="account-security-page">
      <AccountPageHeader title="Security" subtitle="Your account and how it ends" />

      <div className="account-security-danger-card">
        <div className="account-security-danger-header">
          <AlertTriangle size={20} />
          <h3 className="account-security-danger-title">Delete account</h3>
        </div>
        <p className="account-security-danger-description">
          A platform administrator deletes accounts, from Settings › Users. Ask yours to
          delete this one. There is no going back.
        </p>
      </div>
    </div>
  );
}
