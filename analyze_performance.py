import pandas as pd
import numpy as np
import scipy.stats as stats
import matplotlib.pyplot as plt
import os
import sys

def get_performance_desc(z_score, exam_type):
    if z_score >= 1.5:
        return f"way ahead of the class in the {exam_type}"
    elif z_score >= 0.5:
        return f"comfortably above the class mean in the {exam_type}"
    elif z_score >= -0.5:
        return f"around the class mean in the {exam_type}"
    elif z_score >= -1.5:
        return f"left behind the class mean in the {exam_type}"
    else:
        return f"significantly left behind in the {exam_type}"

def main():
    csv_path = 'results/results.csv'
    if not os.path.exists(csv_path):
        print(f"Error: {csv_path} not found.")
        sys.exit(1)

    print("Loading data from results/results.csv...")
    df = pd.read_csv(csv_path)

    # Clean data
    df['cie'] = pd.to_numeric(df['cie'], errors='coerce').fillna(0)
    df['see'] = pd.to_numeric(df['see'], errors='coerce').fillna(0)
    df['total'] = pd.to_numeric(df['total'], errors='coerce').fillna(0)

    # Ask for USN
    usn = input("\nEnter your USN (e.g., 1RN24CI098): ").strip().upper()

    user_data = df[df['usn'] == usn]
    if user_data.empty:
        print(f"No records found for USN {usn}")
        sys.exit(1)

    student_name = user_data.iloc[0]['name']
    print(f"\n{'='*70}")
    print(f"Performance Analysis for {student_name} ({usn})")
    print(f"{'='*70}")

    output_dir = "analysis_output"
    os.makedirs(output_dir, exist_ok=True)
    print(f"\nVisualizations will be saved to the '{output_dir}' directory.\n")

    overall_z_scores = []
    
    for _, row in user_data.iterrows():
        course_code = row['course_code']
        course_name = row['course_name']
        
        course_df = df[df['course_code'] == course_code]
        
        user_cie = row['cie']
        user_see = row['see']
        user_total = row['total']
        
        cie_mean, cie_std = course_df['cie'].mean(), course_df['cie'].std()
        see_mean, see_std = course_df['see'].mean(), course_df['see'].std()
        total_mean, total_std = course_df['total'].mean(), course_df['total'].std()
        
        z_cie = (user_cie - cie_mean) / cie_std if pd.notna(cie_std) and cie_std > 0 else 0
        z_see = (user_see - see_mean) / see_std if pd.notna(see_std) and see_std > 0 else 0
        z_total = (user_total - total_mean) / total_std if pd.notna(total_std) and total_std > 0 else 0
        
        pct_cie = stats.norm.cdf(z_cie) * 100
        pct_see = stats.norm.cdf(z_see) * 100
        pct_total = stats.norm.cdf(z_total) * 100
        
        overall_z_scores.append({'Course': course_code, 'Z_CIE': z_cie, 'Z_SEE': z_see, 'Z_Total': z_total})

        print(f"📚 Subject: {course_name} ({course_code})")
        print(f"  Internals (CIE): {user_cie:.0f} (Avg: {cie_mean:.1f}) -> Percentile: {pct_cie:.1f}%")
        print(f"  Externals (SEE): {user_see:.0f} (Avg: {see_mean:.1f}) -> Percentile: {pct_see:.1f}%")
        print(f"  Total Marks    : {user_total:.0f} (Avg: {total_mean:.1f}) -> Percentile: {pct_total:.1f}%")
        print(f"  Grade: {row['grade']}")
        
        print("  Insights:")
        
        if course_df['see'].max() == 0 or (user_see == 0 and user_cie > 0):
            print("    -> 📌 Fully internal subject.")
            cie_desc = get_performance_desc(z_cie, "internals")
            print(f"    -> You were {cie_desc}.")
        else:
            cie_desc = get_performance_desc(z_cie, "internal")
            see_desc = get_performance_desc(z_see, "external")
            
            # Formulate the natural language insight based on the combination
            if abs(z_cie - z_see) <= 0.5:
                print(f"    -> Consistent: You were {cie_desc}, and maintained that level in the external.")
            elif z_cie > z_see:
                if z_cie >= -0.5 and z_see < -0.5:
                     print(f"    -> ⚠️ You were {cie_desc}, but you got {see_desc}!")
                else:
                     print(f"    -> ⚠️ You dropped: You were {cie_desc}, but ended up {see_desc}.")
            else: # z_see > z_cie
                if z_cie < -0.5 and z_see >= -0.5:
                     print(f"    -> 🚀 Great comeback: You were {cie_desc}, but pushed yourself to be {see_desc}!")
                else:
                     print(f"    -> 📈 Improvement: You were {cie_desc}, and improved to be {see_desc}.")
                     
            if (z_cie - z_see) >= 1.0:
                print("    -> 🚨 HUGE DROP! You lost massive ground relative to your peers in the final exam.")
            elif (z_see - z_cie) >= 1.0:
                print("    -> 🔥 MASSIVE CLUTCH! You overtook a huge portion of the class in the final exam.")

        print("-" * 70)

        # Generate a Normal Distribution Plot for Total Marks
        if total_std > 0:
            x = np.linspace(total_mean - 4*total_std, total_mean + 4*total_std, 100)
            y = stats.norm.pdf(x, total_mean, total_std)
            
            plt.figure(figsize=(10, 5))
            
            # CIE, SEE, Total distributions could be plotted, but Total is best for a single chart.
            # Let's plot all three on one figure using subplots for CIE, SEE, Total
            plt.subplot(1, 3, 1)
            x_cie = np.linspace(cie_mean - 4*cie_std, cie_mean + 4*cie_std, 100)
            y_cie = stats.norm.pdf(x_cie, cie_mean, cie_std) if cie_std > 0 else [1]*100
            plt.plot(x_cie, y_cie, color='skyblue')
            plt.fill_between(x_cie, y_cie, alpha=0.2, color='skyblue')
            plt.axvline(user_cie, color='red', linestyle='dashed', linewidth=2)
            plt.axvline(cie_mean, color='black', linestyle='dashed', linewidth=1)
            plt.title('CIE (Internals)')
            
            plt.subplot(1, 3, 2)
            if see_std > 0:
                x_see = np.linspace(see_mean - 4*see_std, see_mean + 4*see_std, 100)
                y_see = stats.norm.pdf(x_see, see_mean, see_std)
                plt.plot(x_see, y_see, color='salmon')
                plt.fill_between(x_see, y_see, alpha=0.2, color='salmon')
                plt.axvline(user_see, color='red', linestyle='dashed', linewidth=2)
                plt.axvline(see_mean, color='black', linestyle='dashed', linewidth=1)
            plt.title('SEE (Externals)')

            plt.subplot(1, 3, 3)
            plt.plot(x, y, color='blue')
            plt.fill_between(x, y, alpha=0.2, color='blue')
            plt.axvline(user_total, color='red', linestyle='dashed', linewidth=2, label='You')
            plt.axvline(total_mean, color='black', linestyle='dashed', linewidth=1, label='Avg')
            plt.title('Total')
            plt.legend()
            
            plt.suptitle(f'{course_name} Normal Distributions')
            plt.tight_layout()
            
            safe_course_name = "".join([c for c in course_code if c.isalnum()])
            plt.savefig(os.path.join(output_dir, f"{safe_course_name}_distributions.png"))
            plt.close()

    if overall_z_scores:
        z_df = pd.DataFrame(overall_z_scores)
        plt.figure(figsize=(10, 6))
        bar_width = 0.35
        index = np.arange(len(z_df))
        
        plt.bar(index, z_df['Z_CIE'], bar_width, label='CIE (Internals) Z-Score', color='skyblue')
        plt.bar(index + bar_width, z_df['Z_SEE'], bar_width, label='SEE (Externals) Z-Score', color='salmon')
        
        plt.axhline(0, color='black', linewidth=1)
        plt.xlabel('Subjects')
        plt.ylabel('Z-Score (Standard Deviations from Mean)')
        plt.title(f'Relative Performance Across Subjects for {student_name}')
        plt.xticks(index + bar_width / 2, z_df['Course'], rotation=45)
        plt.legend()
        plt.tight_layout()
        
        summary_path = os.path.join(output_dir, "Overall_Performance_Summary.png")
        plt.savefig(summary_path)
        plt.close()

    print("\n✅ Analysis Complete. Check the printed insights above and the generated charts.")

if __name__ == "__main__":
    main()
