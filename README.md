# JobFriend Application Assistant

Paste job ads, check the drafts, and leave with approved documents and answers ready for each employer's form. It runs on your own computer. You press Submit, always.

## Start it

You need Python 3.11 or newer. For PDFs you also need Microsoft Word (Windows) or [LibreOffice](https://www.libreoffice.org/).

**Windows**

```
git clone https://github.com/Transititioned/job_app_assistant
cd job_app_assistant
run.cmd demo
```

**Mac or Linux**

```
git clone https://github.com/Transititioned/job_app_assistant
cd job_app_assistant
./run.sh demo
```

The first run installs what it needs. Your browser then opens http://127.0.0.1:7865 with fictional jobs to try. When you're ready for your own, stop it with Ctrl+C and run `run.cmd` or `./run.sh` without `demo`. Demo data and your own data stay in separate folders.

If something isn't working, run `run.cmd doctor`. It lists what is missing.

## Set up once

1. **My material:** add your name and contact details, then your Word résumés.
2. Under *Facts from your résumés*, untick anything wrong and press **Confirm ticked facts**. Drafts only use facts you've confirmed.
3. For each résumé, fill in *Use for* with words from the job titles it suits, such as `ERP, program manager`.
4. **Questions:** answer the common Australian ones, such as work rights, notice and salary.

## Each batch

1. **Jobs:** paste one ad, or several with a line of `===` between them. Press **Add and prepare**.
2. **Questions:** answer what's waiting. One answer goes to every application that asks the same thing.
3. **Review:** accept or reject each résumé change, read the letter, then approve. Each application is approved by itself.
4. **Apply:** open the employer's page and use the copy sheet or the browser helper. Submit it yourself, then record what happened.

Approved files are also saved in `JobFriend/ready/`, one folder per job.

## With FormFriend

FormFriend can be the only screen you use. JobFriend then runs behind it and has no page of its own.

```
companion.cmd                              start it, and show the pairing code
companion.cmd use-rules C:\Projects\job_alerter    read JobAlerter's résumé rules from another folder
companion.cmd pair                         make a new code and forget the paired extension
```

On Mac or Linux, use `./companion.sh`. If `job_alerter` sits beside this folder, its rules are found without `use-rules`. This path sends your chosen résumé unchanged and never calls an AI service.

JobFriend trusts one browser extension at a time. Pairing FormFriend replaces the browser helper below, and the other way round.

## Browser helper

Works in Chrome and Edge.

1. Open `chrome://extensions` or `edge://extensions` and turn on **Developer mode**.
2. Press **Load unpacked** and choose this repository's `extension` folder.
3. Copy the pairing code from **My material**, under *AI, files and browser helper*.
4. On an employer's form, click the JobFriend icon in the toolbar and paste the code. You only do this once.

| Where | What it does |
|---|---|
| Greenhouse, Lever, Ashby | Fills the page when you press **Fill this page**, and lists what's left for you |
| Any other employer form | Inserts one answer per click, and attaches your files where it can |
| SEEK and LinkedIn | Switched off. Both prohibit automated tools, so use the copy sheet |

It never submits, moves to the next page, ticks a declaration, solves a CAPTCHA or types a password. If a form sits inside another site's page, open the form in its own tab.

## AI wording is optional

It's off to begin with: matching, résumé changes and letters come from rules and your own wording. To get reworded lines, tailored letters and drafted answers, choose a provider under *AI, files and browser helper*:

- **Claude Code on this computer:** uses your existing sign-in.
- **Anthropic API:** set `ANTHROPIC_API_KEY`, and run `.venv\Scripts\python -m pip install -e .[anthropic]` once.
- **OpenAI or a compatible server**, including local models: set `OPENAI_API_KEY`, and install `.[openai]` the same way.

When AI is on, the ad, your confirmed facts and matching résumé lines go to that service. Your contact details don't. Every draft passes a check that blocks figures, tools, titles and qualifications your facts don't support. AI is skipped when an ad restricts it.

## Your files

Everything personal lives in `JobFriend` in your home folder, or wherever `JOBFRIEND_HOME` points. The app refuses to use a folder inside this repository, because the repository is public. Back that folder up yourself.

To connect the Career Website Monitor, have it save job JSON into `JobFriend/inbox/`. The Application Pipeline Manager reads one JSON file per outcome from `JobFriend/outbox/`.

## Commands

```
run.cmd                          open the app
run.cmd doctor                   check the set-up
run.cmd import-resume "My CV.docx"
run.cmd add ads.txt              add ads from a file, or from the inbox if no file is given
run.cmd prepare                  prepare every new job
run.cmd list
run.cmd schemas some-folder      write the JSON schemas
```

## For developers

```
pip install -e .[dev,anthropic,openai]
python -m playwright install chromium
pytest
```

- [What was built, tested and left out](docs/as-built.md)
- [Stage map and contracts](icm/CONTEXT.md)
- [Discovery and design](docs/discovery/README.md)
- [Third-party notices](THIRD_PARTY_NOTICES.md)

This repository is public. Never commit résumés, evidence, answers, contact details, application records or browser profiles.
