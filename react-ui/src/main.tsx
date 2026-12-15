import './cult-tailwind.css';
// Only the selected entry loads its additional presentation styles.
if ((new URLSearchParams(window.location.search).get('ui') ?? 'clean') === 'clean') {
  void import('./clean/entry');
} else {
  void import('./legacy-entry');
}
