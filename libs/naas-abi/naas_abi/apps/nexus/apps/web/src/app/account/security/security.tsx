'use client';

import { AccountPageHeader } from '../components/account-page-header';
import { AccountSectionCard } from '../components/account-section-card';
import './security.css';

// No API lists or revokes a person's own sessions, and none deletes their own
// account: Log out (top right) ends this session, and a platform administrator
// deletes accounts from Settings › Users. The page says so rather than offer
// buttons that do nothing.
export default function SecurityPage() {
  return (
    <div className="account-security-page">
      <AccountPageHeader title="Security" subtitle="Deleting your account" />

      <AccountSectionCard padded>
        <h3 className="account-security-title">Delete account</h3>
        <p className="account-security-description">
          A platform administrator deletes accounts, from Settings › Users. Ask yours to
          delete this one.
        </p>
      </AccountSectionCard>
    </div>
  );
}
