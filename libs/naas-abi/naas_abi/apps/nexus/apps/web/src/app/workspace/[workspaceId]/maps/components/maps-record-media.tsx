'use client';

import { useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import {
  Camera,
  ExternalLink,
  Globe,
  Navigation,
  Phone,
  Search,
} from 'lucide-react';
import type { MapsPinMarker } from '../lib/leaflet-map';
import { resolvePinMedia } from '../lib/maps-pin-media';

type CardPhoto = { url: string; label?: string; source: string };
type PlaceCard = {
  source: string;
  rating?: number;
  reviewCount?: number;
  category?: string;
  website?: string;
  phone?: string;
  address?: string;
  photos?: CardPhoto[];
};

function fallbackPhotos(media: ReturnType<typeof resolvePinMedia>): CardPhoto[] {
  const photos: CardPhoto[] = [];
  if (media.photoUrl) photos.push({ url: media.photoUrl, source: 'cited' });
  photos.push({ url: media.previewUrl, source: 'streetview' });
  return photos;
}

export function MapsRecordMedia({ pin }: { pin: MapsPinMarker }) {
  const t = useTranslations('maps.recordMedia');
  const media = resolvePinMedia(pin);
  const photoLabel = (photo: CardPhoto) =>
    photo.source === 'cited' ? t('cited') : photo.source === 'streetview' ? t('streetView') : photo.label;
  const [card, setCard] = useState<PlaceCard | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    fetch(media.placeCardUrl, { signal: controller.signal })
      .then((res) => (res.ok ? res.json() : null))
      .then((data: PlaceCard | null) => {
        if (data) setCard(data);
      })
      .catch(() => undefined);
    return () => controller.abort();
  }, [media.placeCardUrl]);

  const photos = card?.photos?.length ? card.photos : fallbackPhotos(media);
  const website = card?.website ?? media.websiteUrl;
  const phone = card?.phone ?? media.phone;
  const address = card?.address ?? pin.address ?? pin.detail?.split('\n')[0];
  const category = card?.category ? `${card.category} · ${pin.country || pin.label}` : media.category;
  const rating = card?.rating;
  const reviews = card?.reviewCount;

  return (
    <div className="maps-record-media maps-record-card">
      <div
        className={
          'maps-record-photos' + (photos.length === 1 ? ' maps-record-photos--one' : '')
        }
      >
        {photos.slice(0, 2).map((photo, index) => (
          <a
            key={photo.url + index}
            href={index === 0 ? media.imageSearchUrl : media.streetViewUrl}
            target="_blank"
            rel="noreferrer"
            className="maps-record-photos__item"
          >
            <img src={photo.url} alt="" referrerPolicy="no-referrer" />
            {index === 0 ? (
              <span className="maps-record-photos__see">{t('seePhotos')}</span>
            ) : photoLabel(photo) ? (
              <span className="maps-record-photos__label">{photoLabel(photo)}</span>
            ) : null}
          </a>
        ))}
      </div>
      <h2>{media.title}</h2>
      {typeof rating === 'number' && (
        <p className="maps-record-card__rating">
          {rating.toFixed(1)}
          {typeof reviews === 'number' ? ` · ${t('reviews', { count: reviews })}` : ''}
        </p>
      )}
      {category && <p className="maps-record-card__meta">{category}</p>}
      <div className="maps-record-chips">
        {website && (
          <a className="maps-record-chip" href={website} target="_blank" rel="noreferrer">
            <Globe size={14} /> {t('website')}
          </a>
        )}
        <a className="maps-record-chip" href={media.directionsUrl} target="_blank" rel="noreferrer">
          <Navigation size={14} /> {t('directions')}
        </a>
        <a
          className="maps-record-chip maps-record-streetview"
          href={media.streetViewUrl}
          target="_blank"
          rel="noreferrer"
        >
          <Camera size={14} /> {t('streetView')}
        </a>
        <a
          className="maps-record-chip maps-record-images"
          href={media.imageSearchUrl}
          target="_blank"
          rel="noreferrer"
        >
          <Search size={14} /> {t('searchImages')}
        </a>
        {phone && (
          <a className="maps-record-chip" href={`tel:${phone.replace(/[^\d+]/g, '')}`}>
            <Phone size={14} /> {t('call')}
          </a>
        )}
      </div>
      {address && (
        <p className="maps-record-fact">
          <span>{t('address')}</span> {address}
        </p>
      )}
      {phone && (
        <p className="maps-record-fact">
          <span>{t('phone')}</span> {phone}
        </p>
      )}
      {media.photoSource && (
        <p className="maps-record-fact">
          <a href={media.photoSource} target="_blank" rel="noreferrer">
            {t('citedSource')} <ExternalLink size={12} />
          </a>
        </p>
      )}
    </div>
  );
}
