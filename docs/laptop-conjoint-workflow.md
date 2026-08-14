# Laptop Conjoint Workflow

This guide shows an end-to-end laptop conjoint using EDSL fielding and green analysis.

## 1. Initialize

If the study is not yet specified, start with the packaged agent instructions:

```bash
green status
```

```bash
PROJECT=/tmp/green-laptop
green --project-dir "$PROJECT" init --type generic-conjoint
```

## 2. Define Attributes

```bash
green --project-dir "$PROJECT" dimension add brand --type categorical
green --project-dir "$PROJECT" level add brand Dell Apple Lenovo

green --project-dir "$PROJECT" dimension add ram --type categorical --ordered
green --project-dir "$PROJECT" level add ram 16GB 32GB

green --project-dir "$PROJECT" dimension add price --type continuous --range 1000:2000 --unit USD --grid-count 3
green --project-dir "$PROJECT" constraint add price --monotone decreasing

green --project-dir "$PROJECT" option none --enable
green --project-dir "$PROJECT" validate
```

Optional interaction:

```bash
green --project-dir "$PROJECT" interaction add brand ram
green --project-dir "$PROJECT" reference-levels set brand Dell
```

## 3. Create A Panel

```bash
green --project-dir "$PROJECT" agent-list create panel
green --project-dir "$PROJECT" agent add panel --persona budget_buyer --trait segment=budget --trait technical_comfort=low
green --project-dir "$PROJECT" agent add panel --persona power_user --trait segment=performance --trait technical_comfort=high
green --project-dir "$PROJECT" agent add panel --persona brand_loyalist --trait segment=brand --trait technical_comfort=medium
green --project-dir "$PROJECT" agent-list show panel
```

## 4. Generate Design And Code

```bash
green --project-dir "$PROJECT" design generate \
  --name main \
  --method full-factorial \
  --tasks-per-respondent 12 \
  --alternatives 3 \
  --versions 1 \
  --seed 42

green --project-dir "$PROJECT" design inspect main
green --project-dir "$PROJECT" design validate main

green --project-dir "$PROJECT" field build --design main \
  --job-name main --agent-list panel
```

## 5. Inspect And Price The Jobs Package

```bash
ep inspect "$PROJECT/green_jobs/main/jobs.ep"
ep jobs cost "$PROJECT/green_jobs/main/jobs.ep"
green --project-dir "$PROJECT" plan field --design main --job-name main
```

These checks do not execute model calls. Review the package and fielding plan
before approving execution.

## 6. Run Real EDSL Fielding

```bash
ep run "$PROJECT/green_jobs/main/jobs.ep" --model gpt-5.4-mini \
  --output "$PROJECT/green_jobs/main/results.ep"
green --project-dir "$PROJECT" data import-edsl green_jobs/main/results.ep \
  --design main --job-name main --name field_run_1
green --project-dir "$PROJECT" data quality field_run_1
```

The imported data includes normalized CBC response rows and any agent traits from the generated agent list.

## 7. Estimate

```bash
green estimate mnl --data field_run_1 --name mnl_main
green estimate hb --data field_run_1 --name hb_main --iterations 100 --seed 42
green estimate latent-class --data field_run_1 --name lc_main --classes auto --covariates segment --seed 42

green estimate diagnose mnl_main
```

For quick checks:

```bash
green estimate mnl --data field_run_1 --name counts --method choice-counts
```

## 8. Report

```bash
green report partworths mnl_main
green report importance mnl_main
green report wtp mnl_main --price-dimension price --attribute brand
green report segments mnl_main --trait segment

green report save --name importance_main --kind importance --input mnl_main
green report save --name wtp_brand --kind wtp --input mnl_main --attribute brand
```

## 9. Market Analysis

```bash
green market create laptop_market
green market add-product laptop_market dell_16 brand=Dell ram=16GB price=1000
green market add-product laptop_market apple_32 brand=Apple ram=32GB price=1500

green market simulate mnl_main --market laptop_market --rule share
green market simulate mnl_main --market laptop_market --rule rfc --draws 500 --seed 42

green market sensitivity mnl_main --market laptop_market --vary dell_16.price --range 1000:2000:250
green market optimize mnl_main --market laptop_market --product dell_16 --maximize revenue --attributes brand,ram,price --top 5
```

## 10. Audit

```bash
green status
green log
green validate
green describe .green/models/mnl_main/coefficients.parquet
```
