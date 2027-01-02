// Bug-finding rules only. Vite+ formats the stylesheets.
export default {
  extends: ["stylelint-config-recommended"],
  rules: {
    // CSS Modules
    "selector-pseudo-class-no-unknown": [true, { ignorePseudoClasses: ["global"] }],
    // Compares selectors that never match the same element here.
    "no-descending-specificity": null,
  },
};
