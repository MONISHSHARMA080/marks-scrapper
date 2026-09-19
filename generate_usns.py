import csv
import sys

def main():
    print("--- USN CSV Generator ---")
    prefix = input("Enter the prefix (e.g., 'abc'): ").strip()
    # prefix = "1RN24CI"
    
    try:
        end_num = int(input("Enter the ending number (e.g., 93): ").strip())
    except ValueError:
        print("Error: Please enter a valid integer for the number.")
        sys.exit(1)

    filename = "usn.csv"
    
    # Open the file in write mode
    with open(filename, mode='w', newline='') as file:
        writer = csv.writer(file)
        
        # Optional: Write a header row
        writer.writerow(["USN"])
        
        # Generate and write the rows
        for i in range(1, end_num + 1):
            usn = f"{prefix}{i:03d}"
            writer.writerow([usn])
            
    print(f"\nSuccess! Wrote {end_num} records (from {prefix}{1:03d} to {prefix}{end_num:03d}) to '{filename}'.")

if __name__ == "__main__":
    main()
