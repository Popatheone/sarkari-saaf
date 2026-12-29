/// <reference types="astro/client" />

interface ImportMetaEnv {
  readonly PUBLIC_JOB_STALE_AFTER_DAYS?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
