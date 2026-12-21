'use client';

import { useTheme } from 'next-themes';
import { useState, useEffect } from 'react';
import { useTranslations } from 'next-intl';
import { Sun, Moon, Check, SunMoon } from 'lucide-react';
import { Card } from '@/components/ui/card';
import { AccountPageHeader } from '../components/account-page-header';
import { LanguageCard } from './language-card';
import './appearance.css';

const themes = [
  { id: 'light', icon: Sun },
  { id: 'dark', icon: Moon },
] as const;

export default function AppearancePage() {
  const t = useTranslations('account.appearance');
  const tc = useTranslations('common');
  const { theme, resolvedTheme, setTheme } = useTheme();
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    setMounted(true);
  }, []);

  // Light or Dark only: the theme in use (the organization's default, or the system's, until the
  // person picks one) is the one selected.
  const currentTheme = mounted ? (theme === 'light' || theme === 'dark' ? theme : resolvedTheme) : undefined;

  const handleThemeChange = (newTheme: string) => {
    setTheme(newTheme);
    localStorage.setItem('nexus-theme-user-override', 'true');
  };

  return (
    <div className="account-appearance-page">
      <AccountPageHeader
        title={t('title')}
        subtitle={t('subtitle')}
      />

      {/* A section as on Organization › General and Branding: a 16px icon and a sentence-case title. */}
      <Card
        title={
          <span className="flex items-center gap-2">
            <SunMoon size={16} className="text-muted-foreground" />
            {tc('theme')}
          </span>
        }
        description={t('theme.description')}
        bodyClassName="space-y-4 p-4"
      >
        <div className="account-appearance-theme-grid">
          {themes.map((option) => {
            const Icon = option.icon;
            const isSelected = currentTheme === option.id;

            return (
              <button
                key={option.id}
                type="button"
                onClick={() => handleThemeChange(option.id)}
                className={
                  isSelected
                    ? 'account-appearance-theme-option account-appearance-theme-option-selected'
                    : 'account-appearance-theme-option'
                }
              >
                {isSelected && (
                  <div className="account-appearance-theme-option-check">
                    <Check size={16} />
                  </div>
                )}
                <div className="account-appearance-theme-option-icon">
                  <Icon size={20} />
                </div>
                <div className="account-appearance-theme-option-text">
                  <p className="account-appearance-theme-option-name">{t(`theme.${option.id}.label`)}</p>
                  <p className="account-appearance-theme-option-detail">{t(`theme.${option.id}.description`)}</p>
                </div>
              </button>
            );
          })}
        </div>
        <p className="account-appearance-hint-text">{t('theme.hint')}</p>
      </Card>

      <LanguageCard />
    </div>
  );
}
