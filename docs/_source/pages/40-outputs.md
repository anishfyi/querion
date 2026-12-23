title = "Charts, slides and files"
about = "Ask for the thing you have to hand over. The numbers in it are the ones that were checked."
group = "What it makes"
art = { file = "outputs", focus = ".45 .3", by = "Michelangelo, The Erythraean Sibyl, 1508 to 1512" }
---
## Just ask

Add what you want to the question, or ask for it after the answer:

- "Revenue by month this year, as slides"
- "Give me that as Excel"
- "Make a dashboard of these three"
- "Put it in Power BI"

In the web app, each answer also has buttons for the same things.

| You get | Format | Opens in |
|---|---|---|
| A chart | Picture | Any chat app |
| Slides | `.pptx` | PowerPoint, Keynote, Google Slides |
| A spreadsheet | `.xlsx` | Excel, Numbers, Google Sheets |
| A dashboard | A page on Querion's own address | Any browser |
| A Power BI report | A project, as a zip file | Power BI Desktop |

## Charts

Querion picks the kind that fits the question: a line for time, bars for a ranking, columns for a few periods. Ask for another one if you like. Colours stay readable for colour-blind people, and a chart always starts its bars at zero.

## Slides

Each slide holds one finding, and the finding is its title. The charts are real PowerPoint charts with their numbers behind them. Click one, choose **Edit data**, and change it. The last slide holds the queries.

The deck is set in Arial, because most computers have it. To use your own fonts:

```yaml
outputs:
  slides:
    heading_font: Georgia
    body_font: Calibri
```

## Excel

A summary, one sheet for each chart with its numbers beside it, one for each table, and one with the queries. Totals and changes are formulas, so they follow when you edit a cell.

## Dashboards

A dashboard keeps the queries, not just the picture. When somebody opens it, Querion reads the data again. Each person sees it with their own role, so a column hidden from them stays hidden here.

A dashboard needs results that come from one database. One that was joined from several sources can't be refreshed, and Querion says so.

## Power BI

You get a Power BI project in Microsoft's own documented text format (PBIP, with the model in TMDL). Your confirmed metrics become measures, so the report in Power BI and the answer in the chat mean the same thing by "net sales".

1. Unpack the whole folder and keep it together.
2. Open the `.pbip` file in Power BI Desktop, January 2026 or later. It runs on Windows.
3. Choose **Refresh**. The project holds no loaded data until then. If it reads your database itself, Power BI asks for a sign-in. Use one that can only read. Querion never puts a login in the file.
4. Publish it as you do with any report.

<!--if publish=on-->
Querion can also publish to a workspace for you. This is off until you switch it on, and it needs a sign-in of its own:

```yaml
outputs:
  powerbi:
    publish: true
    tenant_id: ${POWERBI_TENANT_ID}
    client_id: ${POWERBI_CLIENT_ID}
    client_secret: ${POWERBI_CLIENT_SECRET}
    workspace: 00000000-0000-0000-0000-000000000000
```

This is the one place where Querion writes anything outside its own folder. It creates and updates its own reports in the workspace you name, and leaves reports that somebody else made alone.
<!--end-->

{{proof powerbi}}
