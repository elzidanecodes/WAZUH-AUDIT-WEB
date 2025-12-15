"""
Merge many CIC CSV files into a single master.csv (or master.parquet).
Usage:
  python merge_csv.py --input-dir ./ml/data/cic_raw --output ml/data/master.csv --label-from-filename
Options:
  --chunksize N   : read CSV in chunks (reduce memory)
  --sample FRAC   : sample fraction from each file (0.1)
  --to-parquet    : write master.parquet instead of CSV
"""
import argparse, os, sys, glob
import pandas as pd
from tqdm import tqdm

def infer_label_from_filename(fname):
    # try to infer family or category from filename (customize mapping if needed)
    base = os.path.basename(fname).lower()
    # examples: "DoS attacks-Hulk.csv" -> Hulk (family)
    # "Brute Force -Web.csv" -> Brute Force -Web
    # take text after first dash or before .csv
    if '-' in base:
        label = base.split('-',1)[1].rsplit('.',1)[0]
    elif '_' in base:
        label = base.split('_')[-1].rsplit('.',1)[0]
    else:
        label = base.rsplit('.',1)[0]
    # clean spaces and file qualifiers
    return label.replace('_',' ').strip().title()

def merge_csvs(input_dir, output, chunksize=None, sample_frac=None, to_parquet=False, label_from_filename=False):
    files = sorted(glob.glob(os.path.join(input_dir, '*.csv')))
    if not files:
        raise SystemExit("No CSV files found in " + input_dir)
    print(f"Found {len(files)} CSV files")

    # First pass: collect union of columns (to ensure consistent columns)
    all_cols = set()
    for f in files:
        # read only header (fast)
        try:
            df_h = pd.read_csv(f, nrows=0)
            all_cols.update(df_h.columns.tolist())
        except Exception as e:
            print("Warning reading header", f, e)

    # ensure target column exists
    if 'Label' not in all_cols and not label_from_filename:
        print("Warning: no 'Label' column in headers. If you want to set label from filename use --label-from-filename")

    # Prepare output writer
    if to_parquet:
        out_path = output if output.endswith('.parquet') else output + '.parquet'
    else:
        out_path = output if output.endswith('.csv') else output + '.csv'

    first_write = True
    for f in tqdm(files, desc="Merging CSVs"):
        try:
            if chunksize:
                reader = pd.read_csv(f, chunksize=chunksize)
            else:
                reader = [pd.read_csv(f)]
        except Exception as e:
            print("Error reading", f, e)
            continue

        for chunk in reader:
            # align columns: ensure all_cols present
            for c in all_cols:
                if c not in chunk.columns:
                    chunk[c] = pd.NA
            # reorder columns (optional)
            chunk = chunk.reindex(sorted(all_cols), axis=1)

            # optionally derive Label from filename
            if label_from_filename and 'Label' not in chunk.columns:
                lbl = infer_label_from_filename(f)
                chunk['Label'] = lbl

            # sample if requested
            if sample_frac and sample_frac < 1.0:
                chunk = chunk.sample(frac=sample_frac, random_state=42)

            # write append
            if to_parquet:
                # append by writing to partitioned parquet or concat later. simple mode: write separate files to merge later
                base_out = out_path.rsplit('.',1)[0]
                part_path = f"{base_out}__part_{os.path.basename(f)}.parquet"
                chunk.to_parquet(part_path, index=False)
            else:
                if first_write:
                    chunk.to_csv(out_path, index=False, mode='w')
                    first_write = False
                else:
                    chunk.to_csv(out_path, index=False, mode='a', header=False)
    print("Merging done. Output:", out_path)
    if to_parquet:
        print("Note: You have multiple parquet part files (one per CSV). You may want to read them with pyarrow/dask or combine.")

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument('--input-dir', required=True)
    p.add_argument('--output', required=True)
    p.add_argument('--chunksize', type=int, default=None)
    p.add_argument('--sample', type=float, default=None, help='fraction sample from each file (0.1)')
    p.add_argument('--to-parquet', action='store_true')
    p.add_argument('--label-from-filename', action='store_true')
    args = p.parse_args()
    merge_csvs(args.input_dir, args.output, chunksize=args.chunksize, sample_frac=args.sample, to_parquet=args.to_parquet, label_from_filename=args.label_from_filename)
