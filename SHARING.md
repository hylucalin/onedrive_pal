# Sharing OneDrive Pal

This repository uses the pseudonym `golden shaded cat` and the deliberately
non-deliverable address `golden-shaded-cat@example.invalid` for Git authorship.
Automatic commit and tag signing are disabled locally to avoid attaching a
personal signing identity. No remote repository is configured.

Create a sharing archive from the committed source:

```sh
git archive --format=zip --prefix=onedrive_pal/ -o ../onedrive_pal-anonymous.zip HEAD
```

Share the resulting archive. Do not share the working folder or its `.git`
directory directly. Running this application can create personal folder names,
absolute paths, inventory data and copy logs in `config.json`, `.runtime/`,
`copier-state.js` and `live-state*.js`. These are excluded from Git exports by
`.gitattributes` and normally ignored by `.gitignore`.

Review future changes before committing. Git exclusions do not remove private
values accidentally added to other source files. Publishing from a personal
hosting account can still identify that account. Replacing local history does
not erase earlier uploads, hosted history, forks or cached copies.
