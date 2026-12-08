"""Pre-flight prompt-injection scanner (M4): OCR over several renderings, rules, an optional
classifier. Untrusted text found here is data for a reviewer, never instructions for a model."""

from sightguard.scan.model import Finding, ScanReport, Source, Verdict
from sightguard.scan.settings import ScanSettings

__all__ = ["Finding", "ScanReport", "ScanSettings", "Source", "Verdict"]
