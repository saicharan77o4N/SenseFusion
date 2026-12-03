import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile
import zlib

from scripts import prepare_navigation_extended as prepare


class ExtendedDownloadTests(unittest.TestCase):
    def test_bounded_member_crc_and_timestamp(self):
        name='ouster_scan/cloud_1583836603_282411008.pcd'
        payload=b'# .PCD v0.7\nDATA binary\nabc'
        stream=io.BytesIO()
        with zipfile.ZipFile(stream,'w',compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(name,payload)
            info=archive.getinfo(name)
        block=stream.getvalue()
        entry={'filename':name,'timestamp_ns':1583836603282411008,'uncompressed_bytes':len(payload),
               'crc32':format(zlib.crc32(payload),'08x'),'archive':1,'local_header_offset':0,
               'fetch_end_inclusive_with_1024_margin':len(block)-1,'compressed_bytes':info.compress_size}
        with tempfile.TemporaryDirectory(dir=prepare.ROOT) as tmp:
            with patch.object(prepare,'DATA',Path(tmp)),patch.object(prepare,'fetch',return_value=block) as fetch:
                result=prepare.prepare(entry,prepare.Budget())
                self.assertEqual(result['zip_crc32'],entry['crc32'])
                self.assertEqual(fetch.call_args.args[3:],(0,prepare.SIZES[0]))
                self.assertLess(fetch.call_args.args[2],prepare.SIZES[0])
                self.assertEqual((Path(tmp)/Path(name).name).read_bytes(),payload)
            with patch.object(prepare,'DATA',Path(tmp)):
                corrupted={**entry,'crc32':'00000000'}
                with self.assertRaises(ValueError):prepare.prepare(corrupted,prepare.Budget())
                with self.assertRaises(ValueError):prepare.prepare({**entry,'timestamp_ns':0},prepare.Budget())

if __name__=='__main__':unittest.main()
