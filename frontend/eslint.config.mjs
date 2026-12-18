import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  {
    // Answers, documents and file names are only ever text (DECISIONS D-032): no HTML from a
    // string, and nothing in the pages that could load a picture or lead to another address.
    // components/Plain.tsx shows such words. Links inside the site go through next/link.
    files: ["app/**", "components/**"],
    rules: {
      "react/no-danger": "error",
      "no-restricted-syntax": [
        "error",
        {
          selector:
            "JSXOpeningElement[name.name=/^(a|img|iframe|object|embed|video|audio|source|script|link|style)$/]",
          message: "Not in this project, see DECISIONS D-032.",
        },
        {
          selector: "MemberExpression[property.name=/^(innerHTML|outerHTML|insertAdjacentHTML)$/]",
          message: "Not in this project, see DECISIONS D-032.",
        },
      ],
    },
  },
  // Override default ignores of eslint-config-next.
  globalIgnores([
    // Default ignores of eslint-config-next:
    ".next/**",
    "out/**",
    "build/**",
    "next-env.d.ts",
    // Copied from node_modules by scripts/copy-pdfjs.mjs.
    "public/pdfjs/**",
  ]),
]);

export default eslintConfig;
