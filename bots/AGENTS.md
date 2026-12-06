# Bot maintenance rules / Правила сопровождения

- Keep Savva documentation in savva/readme_savva.md, Gosha documentation in gosha/readme_gosha.md. Update behavior documentation in the same commit as the feature.
- Савва: экономичный автоматический порядок deepseek-v4-flash, glm-5.3-flash, minimax-2.7 через Gonka, только затем RusGPT. Не менять порядок без указания владельца. Число 240 является его экономической оценкой, не универсальным тарифом.
- Use a concise English Conventional Commit subject and a bilingual English/Russian body explaining what changed, why, and how it was validated.
- Одна завершённая функция остаётся одним коммитом, даже если изменены десять файлов. Независимые функции разделять, микрокоммиты одной функции не создавать.
- Never commit credentials, runtime databases, conversations, screenshots, private corpora, environment files, model binaries, SSH keys, or backups. Templates must contain placeholders only.
- Никогда не использовать Unicode U+2014 в создаваемых текстах. Не смешивать личные данные разных пользователей, не удалять историю при смене темы.
