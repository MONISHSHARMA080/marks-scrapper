import os
import sys

try:
    import pandas as pd
    import numpy as np
    import scipy.stats as stats
    import matplotlib.pyplot as plt
except ImportError:
    print("Error: Missing required libraries. Please install them using:")
    print("pip install pandas numpy scipy matplotlib")
    sys.exit(1)

def main():
    file_path = 'results/results.csv'
    if not os.path.exists(file_path):
        print(f"Error: '{file_path}' not found in the current directory.")
        print("Please run the script from the directory containing the 'results' folder.")
        sys.exit(1)

    try:
        df = pd.read_csv(file_path)
    except Exception as e:
        print(f"Error reading {file_path}: {e}")
        sys.exit(1)
    
    # Some basic cleaning to ensure columns are strings where necessary
    df.columns = df.columns.str.strip().str.lower()
    if 'usn' not in df.columns:
        print("Error: 'usn' column not found in the dataset.")
        sys.exit(1)
        
    df['usn'] = df['usn'].astype(str).str.strip().str.upper()

    print("=== USN Comparator ===")
    usn = input("Enter the USN to compare: ").strip().upper()
    if usn not in df['usn'].values:
        print("USN not found in the dataset.")
        sys.exit(1)
        
    print("\nFeatures available for comparison:")
    print("1. SGPA")
    print("2. CGPA")
    print("3. CIE (Course Specific)")
    print("4. SEE (Course Specific)")
    print("5. TOTAL (Course Specific)")
    
    choice = input("Select the feature to compare (1-5): ").strip()
    
    feature_map = {'1': 'sgpa', '2': 'cgpa', '3': 'cie', '4': 'see', '5': 'total'}
    if choice not in feature_map:
        print("Invalid choice.")
        sys.exit(1)
        
    feature = feature_map[choice]
    
    # Extract student-level dataframe for SGPA and CGPA
    students_df = df[['usn', 'name', 'sgpa', 'cgpa']].drop_duplicates(subset=['usn'])
    
    if feature in ['sgpa', 'cgpa']:
        data = pd.to_numeric(students_df[feature], errors='coerce').dropna()
        usn_val = pd.to_numeric(students_df[students_df['usn'] == usn][feature], errors='coerce').values
        if len(usn_val) == 0 or np.isnan(usn_val[0]):
            print(f"The {feature.upper()} value for USN {usn} is missing or invalid.")
            sys.exit(1)
        usn_val = usn_val[0]
        title = f"{feature.upper()} Comparison for {usn}"
    else:
        # Course specific
        course_code = input("Enter the course code (e.g., BCS401, BNSK459): ").strip().upper()
        
        # Handle NSS and PE comparability
        if course_code in ['BNSK459', 'BPEK459']:
            print("Note: Treating BNSK459 (NSS) and BPEK459 (PE) as comparable courses.")
            course_df = df[df['course_code'].str.upper().isin(['BNSK459', 'BPEK459'])]
            title = f"{feature.upper()} Comparison for {usn} in NSS/PE (BNSK459/BPEK459)"
        else:
            course_df = df[df['course_code'].str.upper() == course_code]
            title = f"{feature.upper()} Comparison for {usn} in {course_code}"
            
        if course_df.empty:
            print(f"No data found for course code: {course_code}")
            sys.exit(1)
            
        usn_row = course_df[course_df['usn'] == usn]
        if usn_row.empty:
            print(f"USN {usn} did not register for the specified course(s).")
            sys.exit(1)
            
        data = pd.to_numeric(course_df[feature], errors='coerce').dropna()
        usn_val = pd.to_numeric(usn_row[feature], errors='coerce').values
        if len(usn_val) == 0 or np.isnan(usn_val[0]):
            print(f"The {feature.upper()} value for USN {usn} in this course is missing or invalid.")
            sys.exit(1)
        usn_val = usn_val[0]
        
    # Calculate statistics
    mu = np.mean(data)
    sigma = np.std(data, ddof=1)
    
    if sigma == 0 or np.isnan(sigma):
        print("Standard deviation is 0 or invalid. Cannot compute normal distribution.")
        sys.exit(1)
        
    z_score = (usn_val - mu) / sigma
    percentile = stats.norm.cdf(z_score) * 100
    
    print("\n" + "="*30)
    print(f"--- Statistics for {feature.upper()} ---")
    print("="*30)
    print(f"Total valid records: {len(data)}")
    print(f"Mean (µ): {mu:.2f}")
    print(f"Standard Deviation (σ): {sigma:.2f}")
    print(f"USN {usn} Value: {usn_val}")
    print(f"Z-Score: {z_score:.2f}")
    print(f"Percentile: {percentile:.2f}% (Better than {percentile:.2f}% of peers)")
    print("="*30)
    
    # Plotting
    try:
        x = np.linspace(mu - 4*sigma, mu + 4*sigma, 1000)
        y = stats.norm.pdf(x, mu, sigma)
        
        plt.figure(figsize=(10, 6))
        plt.plot(x, y, label='Normal Distribution', color='#2196F3')
        plt.fill_between(x, y, alpha=0.2, color='#2196F3')
        
        # Plot USN position
        plt.axvline(usn_val, color='#F44336', linestyle='dashed', linewidth=2, 
                    label=f'{usn} ({usn_val})')
        
        # Plot Mean position
        plt.axvline(mu, color='#4CAF50', linestyle='dotted', linewidth=2, 
                    label=f'Mean ({mu:.2f})')
        
        plt.title(title)
        plt.xlabel(f"{feature.upper()} Value")
        plt.ylabel("Probability Density")
        plt.legend()
        plt.grid(True, alpha=0.3)
        
        # Format the filename nicely
        safe_course = course_code if feature not in ['sgpa', 'cgpa'] else ''
        if safe_course in ['BNSK459', 'BPEK459']:
            safe_course = 'NSS_PE'
            
        plot_path = f"comparison_{usn}_{feature}_{safe_course}.png".replace('__', '_').strip('_')
        plt.savefig(plot_path, dpi=300, bbox_inches='tight')
        print(f"\nPlot automatically saved to: {os.path.abspath(plot_path)}")
    except Exception as e:
        print(f"\nCould not generate plot: {e}")

if __name__ == "__main__":
    main()
