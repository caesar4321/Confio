import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { LanguageProvider } from '../../contexts/LanguageContext';
import { OfficialChannels } from './FriendlyFooter';

afterEach(() => jest.restoreAllMocks());
it.each(['es-MX', 'pt-BR', 'en-US'])('chooses the official accounts for %s and allows switching', locale => {
  jest.spyOn(navigator, 'language', 'get').mockReturnValue(locale);
  render(<LanguageProvider><OfficialChannels /></LanguageProvider>);
  for (const br of [locale === 'pt-BR', locale !== 'pt-BR']) {
    const handle = br ? 'confio4brasil' : 'confio4world';
    expect(screen.getAllByRole('link').map(a => a.getAttribute('href'))).toEqual([
      'https://www.tiktok.com/@' + handle, 'https://www.instagram.com/' + handle + '/',
      'https://www.youtube.com/channel/' + (br ? 'UCX1uLqWxvP4u1mR3UAtwS6A' : 'UCNiWc8tG8ZRpMjXNlpBXRYg'),
      'https://www.facebook.com/' + (br ? '1496253223571435' : '105522788079123'),
    ]);
    fireEvent.click(screen.getByText(br ? 'Español' : 'Português'));
  }
});
