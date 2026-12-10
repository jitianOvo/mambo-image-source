import json
import unittest
from pathlib import Path
from catalog import parse_models, parse_releases
from presentation import grouped_models, model_info, matches_firmware, friendly_error

FIXTURES=Path(__file__).parent/'fixtures'/'xiaomirom'


class PresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models=parse_models((FIXTURES/'series.html').read_text(encoding='utf-8'))
        cls.by_code={m['codename']:m for m in cls.models}
        cls.releases=parse_releases((FIXTURES/'rom.html').read_text(encoding='utf-8'),cls.by_code['prague'])

    def test_brands_partition_all_phones(self):
        groups={brand:grouped_models(self.models,brand) for brand in ('小米','红米')}
        codes={brand:{item['codename'] for _,items in rows for item in items} for brand,rows in groups.items()}
        self.assertFalse(codes['小米'] & codes['红米'])
        self.assertEqual(codes['小米'] | codes['红米'],set(self.by_code))
        self.assertNotIn('konghou',self.by_code)

    def test_domestic_aliases(self):
        for code,brand,family,label in [
            ('apollo','红米','K 系列','红米 K30S 至尊纪念版'),
            ('rothko','红米','K 系列','红米 K70 至尊版'),
            ('chenfeng','小米','Civi 系列','小米 Civi 4 Pro'),
            ('ziyi','小米','Civi 系列','小米 Civi 2'),
            ('breeze','红米','Note 系列','红米 Note 13R')]:
            with self.subTest(code=code):
                info=model_info(self.by_code[code])
                self.assertEqual((info['brand'],info['series'],info['label']),(brand,family,label))

    def test_generation_numeric_descending(self):
        for brand in ('小米','红米'):
            for family,items in grouped_models(self.models,brand):
                generations=[m['generation'] for m in items]
                self.assertEqual(generations,sorted(generations,reverse=True),(brand,family))
        k=dict(grouped_models(self.models,'红米'))['K 系列']
        numbers=[m['generation'] for m in k]
        self.assertLess(numbers.index(100),numbers.index(90))
        self.assertLess(numbers.index(90),numbers.index(80))

    def test_series_special_cases(self):
        self.assertEqual(model_info(self.by_code['santoni'])['series'],'数字系列')
        self.assertEqual(model_info(self.by_code['atom'])['series'],'X 系列')
        self.assertEqual(model_info(self.by_code['lcsh92'])['generation'],1)

    def test_phone_search_and_brand_boundaries(self):
        self.assertEqual(grouped_models(self.models,'小米','prague'),[])
        result=grouped_models(self.models,'红米','prague')
        self.assertEqual([m['codename'] for _,items in result for m in items],['prague'])
        self.assertEqual(grouped_models(self.models,'红米','nothing exists'),[])

    def test_firmware_filename_version_multiple_tokens(self):
        target=self.releases[0]
        self.assertTrue(matches_firmware(target,target['filename'].upper()))
        self.assertTrue(matches_firmware(target,'OS4.0.6 prague 卡刷'))
        self.assertFalse(matches_firmware(target,'OS4.0.6 线刷'))
        self.assertTrue(matches_firmware(target,'  '))
        self.assertFalse(matches_firmware(target,'[regex*'))

    def test_friendly_errors_do_not_expose_protocol(self):
        for raw in ['HTTP 403 Forbidden','SHA-256 mismatch','所有备用源失效','ValueError: payload','HTTP timed out']:
            message=friendly_error(raw)
            self.assertNotIn('HTTP',message)
            self.assertNotIn('SHA-256',message)
            self.assertNotIn('payload',message)


if __name__=='__main__':unittest.main()
