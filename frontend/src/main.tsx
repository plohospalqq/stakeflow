import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App';
import './index.css';
import { initialDictionary } from './stores/language';

const root = document.getElementById('root');
if (!root) throw new Error('Missing #root element in index.html');

const render = () =>
  createRoot(root).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );

// Ukrainian and Norwegian are fetched on demand; render once the reader's language is here.
// If it cannot be fetched the app still starts, in English.
void initialDictionary.then(render, render);
