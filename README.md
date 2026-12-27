# The Scripted Space website

This is the website of the Scripted Space podcast. GitHub builds it and hosts it for free.

**What happens by itself:** every hour, GitHub reads the podcast's feed (the list Spotify keeps of all episodes). When a new episode is there, it gets its own page and shows up on the homepage. New YouTube videos work the same way once the channel is filled in.

| Place | What's in it |
| --- | --- |
| `config.json` | Links and settings: Spotify, Apple, YouTube, newsletter sign-up |
| `newsletters/` | One file per newsletter, named by date, such as `2026-12-23.md` |
| `pages/` | The words on the homepage, About and the other pages |
| `assets/` | The look, the logo and the fonts |
| `build.py` | Puts it all together into `public/` |
| `data/` | A saved copy of the episode list and covers, in case Spotify can't be reached |

**To see it on your own PC:** run `python build.py`, then `python -m http.server 4321 --directory public`, and open http://localhost:4321.

The fonts are Unbounded (headings) and Kreon (everything else), both under the SIL Open Font License. Their licences are next to them, in `assets/fonts/`. The logo, the texts and the episodes belong to Abhishek M N.
