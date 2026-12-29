try {
  const scale = sessionStorage.getItem('sarkari-saaf:font-scale');
  if (scale === 'sm' || scale === 'md' || scale === 'lg') {
    document.documentElement.setAttribute('data-font-scale', scale);
  }
} catch {
  // Storage may be disabled by browser settings.
}
