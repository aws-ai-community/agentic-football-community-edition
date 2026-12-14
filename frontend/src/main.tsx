import React from 'react';
import ReactDOM from 'react-dom/client';
import { BrowserRouter } from 'react-router';
import App from './App';
import { applyArcadeTheme } from './theme/applyArcadeTheme';

// Task 10A — apply the arcade visual identity (fonts + neon palette) at boot.
applyArcadeTheme();

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <BrowserRouter>
      <App />
    </BrowserRouter>
  </React.StrictMode>
);
