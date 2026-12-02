
This is the root directory of our Hugo install.

- `static/` directory - Whatever in this directory will be mirrored to the `public/` directory without any changes being made to it.

- `assets/` directory - Inteded for files that Hugo pre-processes, such as CSS and Javascript.

## Blog

The Blog menu links to `/blog/`, which shows full posts newest first, with 10
posts per page and Older/Newer navigation. Each title links to its individual
post. When there are no published posts, the feed displays "No posts yet."

Each post is a Hugo leaf bundle: a directory containing `index.md` and its images.
To start a post, copy `content/blog/sample-post/` to `content/blog/your-post-name/`
and edit the copy. Its URL will be `/blog/your-post-name/`.

Set the title and an explicit `date` timestamp (including its time zone offset)
in the front matter. The feed sorts by this date, not file modification time;
editing a post does not change its position unless you change `date`. The date
is displayed on both the feed and the individual post. Avoid identical
timestamps if the order of two posts matters.

The templates supply the post title, so start body headings at `##`.
Reference adjacent images with Markdown, for example:

```markdown
![Describe the image here.](sample.svg)
```

To preview the sample and other drafts, run from this directory:

```bash
hugo server --buildDrafts
```

Open the local URL printed by Hugo and visit `/blog/`. This preview serves the
static site; the homepage's outage API requires the application server.

Set `draft: false` when ready to publish, then run `./bin/build-site.sh` from the
repository root. Normal builds exclude drafts and future-dated posts. A future
date requires a new build after that time; Hugo does not publish on a timer.


